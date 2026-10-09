from datetime import datetime
from django.conf import settings
from typing import Dict
import logging

from .GradientCalculator import GradientCalculator, GradientParamsError  # noqa: F401（导出供视图层 except）

logger = logging.getLogger(__name__)


class AdmissionProbabilityPredictor:
    """
    录取概率预测器（统一入口，M3-8 起内核＝等效分分差法 BC-2/Q7）

    接口红线（保持不破）：
    - predict() 既有参数（student/admission_major/year/score/rank）名称、顺序、语义不变，
      双调用风格兼容：A) predict(student, admission_major, year)（PlanGenerator/testscripts）
      B) predict(score=..., rank=..., admission_major=..., year=...)（两个预测视图）
    - 既有返回键保留：probability / gradient / confidence / scenario / model_version /
      hist_years_used / rank_anchors / gradient_label（probability 自 M3-8 起为兼容字段，
      业务决策以 gradient 为准——§4.7.1）
    - 末尾追加可选关键字参数 gradient_params（BC-3 注入通道），返回键只增不减
    """

    def __init__(self):
        self.config = settings.AI_ANALYSIS_CONFIG.get('prediction', {})
        self.kernel = GradientCalculator()
        logger.info("AdmissionProbabilityPredictor 初始化完成（内核：等效分分差 M3-8）",
                    extra={'config_keys': list(self.config.keys())})

    def predict(self, student=None, admission_major=None, year=None,
                score=None, rank=None, gradient_params=None) -> Dict:
        if admission_major is None:
            raise ValueError("缺少招生专业（admission_major）")
        if student is not None:
            if rank is None:
                rank = getattr(student, 'rank', None)
            if score is None:
                score = getattr(student, 'score', None)
        if year is None:
            code = getattr(admission_major, 'admission_code', None)
            year = code.admission_year if code else datetime.now().year

        logger.info("开始执行录取档位计算（等效分分差内核）", extra={
            'student_id': getattr(student, 'id', None),
            'admission_major_id': admission_major.id,
            'year': year,
            'has_rank': rank is not None and str(rank).strip() != '',
            'has_score': score is not None and str(score).strip() != '',
            'param_injected': bool(gradient_params),
        })

        result = self.kernel.calculate(
            student=student, admission_major=admission_major, year=int(year),
            score=score, rank=rank, gradient_params=gradient_params,
        )

        # 保持既有行为：gradient_label 由统一入口保证存在（内核各分支亦已给出）
        if 'gradient_label' not in result:
            labels = {'rush': '冲刺', 'stable': '稳妥', 'safe': '保底'}
            result['gradient_label'] = labels.get(result.get('gradient'))
        return result
