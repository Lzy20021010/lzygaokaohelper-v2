from datetime import datetime
from django.conf import settings
from typing import Dict
from core_data.models import AdmissionMajorCode
from workflow.models import Student
from .LightGBMPredictor import LightGBMAdmissionPredictor
import logging

logger = logging.getLogger(__name__)

class AdmissionProbabilityPredictor:
    """
    录取概率预测器（统一入口）

    根据考试类型自动选择对应的 LightGBM 模型
    """
    def __init__(self):
        self.config = settings.AI_ANALYSIS_CONFIG.get('prediction', {})
        self._predictors = {}  # 缓存已加载的预测器
        
        logger.info("AdmissionProbabilityPredictor 初始化完成", extra={
            'config_keys': list(self.config.keys()),
            'cache_size': len(self._predictors)
        })
    
    def predict(self, student: Student, admission_major: AdmissionMajorCode, year: int = None) -> Dict:
        """
        预测录取概率

        Args:
            student: Student 对象（包含成绩和位次信息）
            admission_major: AdmissionMajorCode 对象
            year: 招生年份
            
        Returns:
            预测结果字典
        """
        logger.info("开始执行录取概率预测", extra={
            'student_id': student.id,
            'admission_major_id': admission_major.id,
            'exam_type': getattr(getattr(admission_major, 'admission_code', None), 'exam_type', 'GK'),
            'year': year or datetime.now().year
        })

        # 获取考试类型（从 admission_code 获取）
        exam_type = admission_major.admission_code.exam_type if hasattr(admission_major, 'admission_code') and admission_major.admission_code else 'GK'
        
        # 获取或创建预测器
        predictor_key = f"{exam_type}_{year or 'current'}"
        if predictor_key not in self._predictors:
            logger.debug("初始化新的预测器实例", extra={'predictor_key': predictor_key, 'exam_type': exam_type})
            self._predictors[predictor_key] = LightGBMAdmissionPredictor(
                exam_type=exam_type
            )
        
        predictor = self._predictors[predictor_key]
        
        # 执行预测（直接传入 student 对象）
        result = predictor.predict(student, admission_major, year)
        logger.info("录取概率预测完成", extra={'result_probability': result['probability'], 'gradient': result['gradient']})
        
        # 添加梯度标签的中文说明
        gradient_labels = {
            'rush': '冲刺',
            'stable': '稳妥',
            'safe': '保底',
        }
        result['gradient_label'] = gradient_labels.get(result['gradient'], '未知')
        logger.debug("添加梯度中文标签", extra={'gradient': result['gradient'], 'label': result['gradient_label']})
        
        return result