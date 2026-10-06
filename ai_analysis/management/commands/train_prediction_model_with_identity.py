"""
管理命令：构建专业身份映射并训练录取概率预测模型（无侵入版本）

功能：
1. 智能提取招生类型特征（高本贯通、中外合作等）
2. 自动识别院校更名情况
3. 动态计算跨年度专业身份（不存储到数据库）
4. 基于身份映射训练 LightGBM 模型

数据范围：2023-2025 年

特点：
- 零侵入现有模型
- 无需数据库迁移
- 符合项目开发约束
- 生产环境可用
"""
from datetime import datetime
from django.conf import settings
from django.core.management.base import BaseCommand
from sklearn.model_selection import train_test_split
from sklearn.metrics import roc_auc_score, classification_report
from pathlib import Path
from core_data.models import AdmissionData, AdmissionMajorCode
from workflow.models import Student
from ai_analysis.services.FeatureEngineer import AdmissionFeatureEngineer
from ai_analysis.services.ProfessionalIdentityMapper import ProfessionalIdentityMapper
import lightgbm as lgb
import joblib
import pandas as pd
import numpy as np

class Command(BaseCommand):
    help = '构建专业身份映射并训练录取概率预测模型（无侵入版本）'

    def add_arguments(self, parser):
        parser.add_argument(
            '--exam-type',
            choices=['GK', 'VE'],
            default='GK',
            help='考试类型：GK=普通高考，VE=高职分类考试'
        )
        parser.add_argument(
            '--years',
            type=str,
            default='2023-2025',
            help='训练年份范围，格式："2023-2025" 或单个年份 "2025"'
        )
        parser.add_argument(
            '--min-samples',
            type=int,
            default=50,
            help='最少样本数要求（默认 50）'
        )
        parser.add_argument(
            '--output',
            type=str,
            default=None,
            help='输出模型文件名（可选，默认自动生成）'
        )
        parser.add_argument(
            '--build-mapping-only',
            action='store_true',
            help='仅构建专业身份映射，不训练模型'
        )
        parser.add_argument(
            '--no-cache',
            action='store_true',
            help='不使用缓存（强制重新计算所有身份）'
        )

    def handle(self, *args, **options):
        exam_type = options['exam_type']
        years_str = options['years']
        min_samples = options['min_samples']
        output_file = options['output']
        build_mapping_only = options['build_mapping_only']
        no_cache = options['no_cache']

        self.stdout.write('=' * 60)
        self.stdout.write(self.style.SUCCESS(f'开始处理 {exam_type} 专业身份映射与模型训练（无侵入版）'))
        self.stdout.write('=' * 60)

        # 解析年份范围
        if years_str:
            if '-' in years_str:
                start_year, end_year = map(int, years_str.split('-'))
                years = list(range(start_year, end_year + 1))
            else:
                years = [int(years_str)]
        else:
            # 默认使用 2023-2025
            years = [2023, 2024, 2025]

        self.stdout.write(f'\n训练年份：{years}')
        self.stdout.write(f'最小样本数：{min_samples}')
        if no_cache:
            self.stdout.write(self.style.WARNING('⚠ 禁用缓存模式：将重新计算所有身份'))

        # 步骤 1：分析专业身份
        self.stdout.write('\n[步骤 1/3] 分析专业身份...')
        identity_count = self._analyze_professional_identities(exam_type, years, no_cache)
        self.stdout.write(self.style.SUCCESS(f'✓ 识别出 {identity_count} 个唯一专业身份'))

        if build_mapping_only:
            self.stdout.write(self.style.SUCCESS('\n✓ 专业身份分析完成，退出'))
            return

        # 步骤 2：准备训练数据
        self.stdout.write('\n[步骤 2/3] 准备训练数据...')
        X, y, feature_columns = self._prepare_training_data_with_identity(
            exam_type, years, min_samples
        )

        if X is None or len(X) < min_samples:
            self.stdout.write(self.style.ERROR(
                f'✗ 训练数据不足（需要至少{min_samples}条，实际{len(X) if X is not None else 0}条）'
            ))
            return

        self.stdout.write(self.style.SUCCESS(
            f'✓ 数据集规模：{len(X)} 条样本，{len(feature_columns)} 个特征'
        ))

        # 步骤 3：训练模型
        self.stdout.write('\n[步骤 3/3] 训练 LightGBM 模型...')
        model = self._train_lightgbm_model(X, y, feature_columns)

        # 评估模型
        self.stdout.write('\n[模型评估]')
        self._evaluate_model(model, X, y)

        # 保存模型
        if output_file is None:
            timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
            output_file = f'{exam_type.lower()}_{timestamp}_predictor.pkl'

        model_dir = settings.AI_ANALYSIS_CONFIG.get('prediction', {}).get('model_dir')
        output_path = Path(model_dir) / output_file

        output_path.parent.mkdir(parents=True, exist_ok=True)
        joblib.dump(model, output_path)

        self.stdout.write(self.style.SUCCESS(
            f'\n✓ 模型已保存至：{output_path}'
        ))
        self.stdout.write(self.style.SUCCESS(f'✓ 特征数量：{len(feature_columns)}'))
        self.stdout.write(self.style.SUCCESS(f'✓ 特征列表：{feature_columns[:10]}...（共{len(feature_columns)}个）'))

    def _analyze_professional_identities(self, exam_type: str, years: list, no_cache: bool = False) -> int:
        """
        分析专业身份（不存储到数据库）

        返回唯一身份数量
        """
        # 查询所有相关专业
        admission_majors = AdmissionMajorCode.objects.filter(
            admission_code__exam_type=exam_type,
            admission_code__admission_year__in=years
        ).select_related(
            'admission_code',
            'admission_code__university',
            'major'
        )

        self.stdout.write(f'  待处理招生专业数：{admission_majors.count()}')

        # 使用映射器动态计算身份
        unique_identities = set()

        for am in admission_majors:
            try:
                identity = ProfessionalIdentityMapper.get_or_compute_identity(
                    am,
                    use_cache=not no_cache
                )
                unique_identities.add(identity['identity_hash'])
            except Exception as e:
                self.stdout.write(self.style.ERROR(
                    f'  ✗ 处理失败：{am} - {e}'
                ))
                continue

        return len(unique_identities)

    # 基于专业身份准备训练数据（使用动态分组）
    def _prepare_training_data_with_identity(self, exam_type: str, years: list, min_samples: int):
        feature_engineer = AdmissionFeatureEngineer()

        all_features = []
        all_labels = []

        # 查询所有招生专业
        admission_majors = AdmissionMajorCode.objects.filter(
            admission_code__exam_type=exam_type,
            admission_code__admission_year__in=years
        ).select_related(
            'admission_code',
            'admission_code__university',
            'major'
        )

        # 按身份分组
        grouped = ProfessionalIdentityMapper.group_by_identity(admission_majors)

        self.stdout.write(f'  唯一专业身份数：{len(grouped)}')

        # 遍历每个身份组
        for identity_hash, group_data in grouped.items():
            identity = group_data['identity']
            admission_majors_in_group = group_data['admission_majors']

            # 获取该组所有录取数据
            admission_datas = AdmissionData.objects.filter(
                admission_major__in=admission_majors_in_group
            ).select_related(
                'admission_major',
                'admission_major__admission_code',
                'admission_major__admission_code__university'
            ).order_by('admission_major__admission_code__admission_year')

            if len(admission_datas) < 2:
                continue

            # 构建样本
            for i, data in enumerate(admission_datas[1:], 1):
                # VE 考试可能没有位次数据，只要求有分数即可
                if exam_type == 'VE':
                    # 高职分类：只要求有最低分
                    if not data.lowest_score:
                        continue
                else:
                    # 普通高考：要求分数和位次都有
                    if not (data.lowest_score and data.admission_rank):
                        continue
                
                # 扩大分数波动范围，增加样本多样性
                mock_score = float(data.lowest_score) + np.random.uniform(-30, 30)
                
                # 位次处理：如果有位次数据则使用，否则设为 None
                if data.admission_rank:
                    try:
                        mock_rank = float(data.admission_rank) * np.random.uniform(0.7, 1.5)
                    except (ValueError, TypeError):
                        mock_rank = None
                else:
                    mock_rank = None

                mock_student = Student(
                    score=str(mock_score),
                    rank=str(mock_rank) if mock_rank is not None else None,
                    exam_type=exam_type,
                    candidate_type=identity['candidate_type'],
                    admission_year=data.admission_major.admission_code.admission_year,
                )

                features = feature_engineer.build_feature_vector(
                    mock_student,
                    data.admission_major,
                    data.admission_major.admission_code.admission_year
                )

                if features is not None:
                    # 添加身份特征（确保为数值类型）
                    features['identity_university_id'] = int(identity['university_id'])
                    
                    # 修复：major_catalog_id 可能为 None，需要转换为整数
                    major_id = identity['major_catalog_id']
                    features['identity_major_id'] = int(major_id) if major_id is not None else 0

                    # 新增：关键特征 - 分数与最低录取分的差值
                    features['score_vs_lowest'] = mock_score - float(data.lowest_score)
                    
                    # 新增：关键特征 - 位次与最低录取位次的比值（仅当有位次数据时）
                    if data.admission_rank:
                        try:
                            rank_float = float(data.admission_rank)
                            if rank_float > 0 and mock_rank is not None:
                                features['rank_ratio'] = mock_rank / rank_float
                            else:
                                features['rank_ratio'] = 1.0
                        except (ValueError, TypeError):
                            features['rank_ratio'] = 1.0
                    else:
                        features['rank_ratio'] = 1.0

                    # 招生类型特征编码
                    program_type_encoding = self._encode_program_type(identity['program_type'])
                    features['program_type_encoded'] = program_type_encoding

                    all_features.append(features)

                    # 标签生成
                    label = 1 if mock_score >= float(data.lowest_score) else 0
                    all_labels.append(label)

        if len(all_features) < min_samples:
            return None, None, None

        # 合并特征
        X = pd.concat(all_features, ignore_index=True)
        y = np.array(all_labels)

        # 修复：确保所有列都是数值类型
        for col in X.columns:
            X[col] = pd.to_numeric(X[col], errors='coerce').fillna(0)
        
        # 转换为 float32 以节省内存并提高 LightGBM 兼容性
        for col in X.columns:
            X[col] = X[col].astype('float32')

        feature_columns = list(X.columns)

        return X, y, feature_columns

    def _encode_program_type(self, program_type: str) -> int:
        """
        招生类型特征编码

        规则：
        - 0: 普通类（无特殊标记）
        - 1: 高本贯通
        - 2: 闽台合作
        - 3: 中外合作
        - 4: 面向设区市招生
        - 5: 定向培养
        - 6: 其他特殊类型
        """
        if not program_type:
            return 0

        type_map = {
            '高本贯通': 1,
            '闽台合作': 2,
            '中外合作': 3,
            '面向南平': 4,
            '面向泉州': 4,
            '定向专业': 5,
            '定向专业，高本贯通': 5,
            '公费师范，福州': 5,
            '公费师范，龙岩': 5,
            '公费师范，南平': 5,
            '公费师范，宁德': 5,
            '公费师范，泉州': 5,
            '公费师范，三明': 5,
            '公费师范，漳州': 5,
            '国有林场定向，龙岩市': 5,
            '国有林场定向，宁德市': 5,
            '国有林场定向，泉州市': 5,
            '乡镇林业站定向，光泽县': 5,
            '乡镇林业站定向，建瓯市': 5,
            '乡镇林业站定向，将乐县': 5,
            '乡镇林业站定向，宁化县': 5,
            '乡镇林业站定向，平和县': 5,
            '乡镇林业站定向，邵武市': 5,
            '乡镇林业站定向，顺昌县': 5,
            '乡镇林业站定向，松溪县': 5,
            '乡镇林业站定向，泰宁县': 5,
            '乡镇林业站定向，武夷山市': 5,
            '乡镇林业站定向，新罗区': 5,
            '乡镇林业站定向，延平区': 5,
            '乡镇林业站定向，尤溪县': 5,
            '乡镇林业站定向，政和县': 5,
        }

        return type_map.get(program_type, 6)

    # 训练 LightGBM 模型
    def _train_lightgbm_model(self, X, y, feature_columns):
        params = {
            'objective': 'binary',
            'metric': 'auc',
            'learning_rate': 0.05,
            'num_leaves': 31,
            'max_depth': 6,
            'feature_fraction': 0.8,
            'bagging_fraction': 0.8,
            'bagging_freq': 5,
            'verbose': -1,
            'seed': 42,
        }

        # 划分训练集和测试集
        X_train, X_test, y_train, y_test = train_test_split(
            X, y, test_size=0.2, random_state=42, stratify=y
        )

        # 创建 Dataset
        train_data = lgb.Dataset(X_train, label=y_train)
        val_data = lgb.Dataset(X_test, label=y_test, reference=train_data)

        # 训练
        model = lgb.train(
            params,
            train_data,
            num_boost_round=1000,
            valid_sets=[train_data, val_data],
            callbacks=[
                lgb.early_stopping(stopping_rounds=50),
                lgb.log_evaluation(period=100)
            ]
        )

        # 保存特征列顺序
        model.feature_name_ = feature_columns

        return model

    # 评估模型性能
    def _evaluate_model(self, model, X, y):
        # 预留 20% 数据作为测试集
        _, X_test, _, y_test = train_test_split(X, y, test_size=0.2, random_state=42)

        # 预测
        y_pred_proba = model.predict(X_test)
        y_pred = (y_pred_proba >= 0.5).astype(int)

        # AUC
        auc = roc_auc_score(y_test, y_pred_proba)
        self.stdout.write(f'AUC-ROC: {auc:.4f}')

        if auc < 0.75:
            self.stdout.write(self.style.WARNING('⚠ AUC 低于 0.75，模型性能可能不足'))
        elif auc >= 0.85:
            self.stdout.write(self.style.SUCCESS(f'✓ AUC 达到 {auc:.4f}，性能优秀'))
        else:
            self.stdout.write(self.style.SUCCESS(f'✓ AUC 达到 {auc:.4f}，性能良好'))

        # 分类报告
        self.stdout.write('\n分类报告:')
        self.stdout.write(classification_report(y_test, y_pred, digits=4))