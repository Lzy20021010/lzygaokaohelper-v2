from common.utils.CacheManager import CacheManager
from datetime import datetime
from django.conf import settings
from workflow.models import Student
from core_data.models import AdmissionMajorCode
from .FeatureEngineer import AdmissionFeatureEngineer
from pathlib import Path
from typing import Dict
import joblib
import logging

logger = logging.getLogger(__name__)

class LightGBMAdmissionPredictor:
    """
    LightGBM 录取概率预测器

    功能：
    1. 加载预训练模型
    2. 执行概率预测
    3. 计算冲稳保梯度
    4. 集成 Redis 缓存
    """

    def __init__(self, exam_type: str = 'GK', model_name: str = None):
        """
        初始化预测器

        Args:
            exam_type: 考试类型（'GK'或'VE'）
            model_name: 模型文件名（可选，默认从配置读取）
        """
        self.exam_type = exam_type
        self.config = settings.AI_ANALYSIS_CONFIG.get('prediction', {})

        # 确定模型路径
        if model_name is None:
            model_name = self.config.get(
                'default_model_gk' if exam_type == 'GK' else 'default_model_ve'
            )

        model_dir = self.config.get('model_dir')
        self.model_path = Path(model_dir) / model_name

        # 加载模型
        self.model = self._load_model()

        # 初始化特征工程
        self.feature_engineer = AdmissionFeatureEngineer()

        # 缓存配置
        self.cache_enabled = self.config.get('cache_predictions', True)
        self.min_confidence = self.config.get('min_confidence', 0.6)

        logger.info("LightGBMAdmissionPredictor 初始化完成", extra={
            'exam_type': self.exam_type,
            'model_path': str(self.model_path),
            'cache_enabled': self.cache_enabled,
            'min_confidence': self.min_confidence
        })

    # 加载 LightGBM 模型
    def _load_model(self):
        if not self.model_path.exists():
            logger.error("模型文件不存在", extra={'model_path': str(self.model_path)})
            raise FileNotFoundError(
                f"模型文件不存在：{self.model_path}\n"
                f"请先运行管理命令训练模型：python manage.py train_prediction_model"
            )

        try:
            model = joblib.load(self.model_path)
            logger.info("模型加载成功", extra={'model_path': str(self.model_path)})
            return model
        except Exception as e:
            logger.critical("模型加载失败", exc_info=True, extra={'model_path': str(self.model_path)})
            raise RuntimeError(f"模型加载失败：{e}")

    def predict(self, student: Student, admission_major: AdmissionMajorCode, year: int = None) -> Dict:
        """
        预测录取概率

        Args:
            student: Student 对象
            admission_major: AdmissionMajorCode 对象
            year: 招生年份

        Returns:
            预测结果字典：
            {
                'probability': 0.85,  # 录取概率
                'gradient': 'stable',  # 冲/稳/保
                'confidence': 0.92,  # 置信度
                'scenario': 1,  # 场景（1=当年数据可用，2=参考往年）
            }
        """
        logger.info("开始执行预测", extra={
            'student_id': student.id,
            'admission_major_id': admission_major.id,
            'year': year or datetime.now().year,
            'exam_type': self.exam_type
        })

        # 尝试从缓存读取
        cache_key = self._generate_cache_key(student.id, admission_major.id, year)
        if self.cache_enabled:
            cached_result = CacheManager.get(cache_key)
            if cached_result:
                logger.info("缓存命中，跳过模型推理", extra={'cache_key': cache_key})
                return cached_result

        # 构建特征向量
        feature_df = self.feature_engineer.build_feature_vector(student, admission_major, year)

        if feature_df is None:
            logger.warning("特征向量构建失败", extra={
                'student_id': student.id,
                'admission_major_id': admission_major.id
            })
            raise ValueError("特征提取失败")

        # 执行预测
        probability = self._predict_probability(feature_df)

        # 计算置信度
        confidence = self._calculate_confidence(feature_df, probability)

        # 判断梯度（冲/稳/保）
        gradient = self._determine_gradient(probability)

        # 获取场景信息
        scenario = feature_df.get('scenario', [2])[0]

        result = {
            'probability': round(probability, 4),
            'gradient': gradient,
            'confidence': round(confidence, 4),
            'scenario': int(scenario),
            'model_version': getattr(self.model, 'num_trees', lambda: 0)()
        }

        # 写入缓存
        if self.cache_enabled:
            timeout = settings.CACHE_TIMEOUT.get('ai_analysis', 7200)
            CacheManager.set(cache_key, result, timeout=timeout)
            logger.debug("预测结果已写入缓存", extra={'cache_key': cache_key, 'timeout': timeout})

        logger.info("预测完成", extra=result)
        return result

    def _predict_probability(self, feature_df) -> float:
        """
        执行概率预测

        Args:
            feature_df: 特征 DataFrame

        Returns:
            录取概率（0-1）
        """
        logger.debug("开始执行模型预测", extra={'feature_shape': feature_df.shape})

        # 确保特征列顺序与训练时一致
        expected_features = self.model.feature_name_
        missing_cols = set(expected_features) - set(feature_df.columns)

        if missing_cols:
            logger.warning("特征缺失，将填充默认值", extra={'missing_features': list(missing_cols)})
            # 填补缺失列
            for col in missing_cols:
                feature_df[col] = 0

        # 按正确顺序排列特征
        feature_df = feature_df[expected_features]

        # 预测
        probability = self.model.predict(feature_df)[0]
        logger.debug("模型预测完成", extra={'raw_probability': probability})
        return float(probability)

    def _calculate_confidence(self, feature_df, probability: float) -> float:
        """
        计算预测置信度

        考虑因素：
        1. 数据完整性（当年数据是否可用）
        2. 历史数据量
        3. 概率分布位置（接近 0.5 时置信度降低）
        """
        logger.debug("开始计算置信度", extra={
            'input_probability': probability,
            'feature_keys': list(feature_df.keys())
        })

        base_confidence = 0.9

        # 数据完整性因子
        completeness = feature_df.get('data_completeness', [0.7])[0]
        confidence = base_confidence * completeness

        # 历史数据量因子
        years_of_data = feature_df.get('years_of_data', [3])[0]
        data_factor = min(1.0, years_of_data / 5.0)  # 最多 5 年数据
        confidence *= data_factor

        # 概率极端性因子（远离 0.5 时更可信）
        extremity = abs(probability - 0.5) * 2
        confidence *= (0.8 + 0.4 * extremity)

        result = min(1.0, max(0.0, confidence))
        logger.debug("置信度计算完成", extra={'confidence': result})
        return result

    def _determine_gradient(self, probability: float) -> str:
        """
        判断冲稳保梯度

        规则：
        - 冲刺：概率 < 0.4
        - 稳妥：0.4 <= 概率 < 0.7
        - 保底：概率 >= 0.7
        """
        logger.debug("判断冲稳保梯度", extra={'probability': probability})
        if probability < 0.4:
            return 'rush'  # 冲刺
        elif probability < 0.7:
            return 'stable'  # 稳妥
        else:
            return 'safe'  # 保底

    # 生成缓存键
    def _generate_cache_key(self, student_id: int, major_id: int, year: int) -> str:
        key = CacheManager.get_key(
            'ai_analysis',
            'prediction',
            f'student-{student_id}:major-{major_id}:year-{year}'
        )
        logger.debug("生成缓存键", extra={'cache_key': key})
        return key

    def batch_predict(self, students: list, admission_major: AdmissionMajorCode, year: int = None) -> list:
        """
        批量预测

        Args:
            students: Student 对象列表
            admission_major: AdmissionMajorCode 对象
            year: 招生年份

        Returns:
            预测结果列表
        """
        logger.info("开始批量预测", extra={
            'student_count': len(students),
            'admission_major_id': admission_major.id,
            'year': year
        })

        results = []
        success_count = 0
        error_count = 0

        for student in students:
            try:
                result = self.predict(student, admission_major, year)
                result['student_id'] = student.id
                result['student_name'] = student.name
                results.append(result)
                success_count += 1
            except Exception as e:
                error_result = {
                    'student_id': student.id,
                    'error': str(e),
                }
                results.append(error_result)
                logger.error("批量预测单个样本失败", exc_info=True, extra={
                    'student_id': student.id,
                    'admission_major_id': admission_major.id
                })
                error_count += 1

        logger.info("批量预测完成", extra={
            'total': len(students),
            'success': success_count,
            'failed': error_count
        })
        return results