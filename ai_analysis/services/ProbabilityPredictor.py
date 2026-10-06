from common.utils.CacheManager import CacheManager
from core_data.models import AdmissionData
from datetime import datetime
from django.conf import settings
from typing import Dict, List, Optional, Tuple
import logging
import re

logger = logging.getLogger(__name__)


class RankIntervalRulePredictor:
    """
    位次区间规则预测器（v2 替代 SCSO-LightGBM 链路）

    原理：取该招生专业近 3 年投档位次的 P25/P50/P75 分位作锚点，
    用考生位次与锚点比较映射为录取概率，再按 settings.gradient_thresholds 定档冲/稳/保。

    特性：
    - 确定性纯函数：相同输入 -> 相同输出（不依赖时间戳/随机数）
    - 无历史数据不编造：返回中性概率 + 低置信度 + 明确标注
    - 接口契约与 v1 保持一致：probability/gradient/confidence/scenario/model_version
    """

    LOOKBACK_YEARS = 3
    CONFIDENCE_BY_YEARS = {3: 0.90, 2: 0.75, 1: 0.60, 0: 0.30}
    NO_DATA_PROBABILITY = 0.5
    RULE_VERSION = 'rank-interval-rule-v1'

    def __init__(self, exam_type: str = 'GK'):
        self.exam_type = exam_type
        self.config = settings.AI_ANALYSIS_CONFIG.get('prediction', {})
        self.cache_enabled = self.config.get('cache_predictions', True)
        logger.info("RankIntervalRulePredictor 初始化完成", extra={
            'exam_type': self.exam_type,
            'cache_enabled': self.cache_enabled,
            'lookback_years': self.LOOKBACK_YEARS
        })

    @staticmethod
    def parse_rank(value) -> Optional[float]:
        """位次解析：容忍字符串带非数字字符（如 12,345），无效返回 None"""
        if value is None:
            return None
        try:
            cleaned = re.sub(r'[^\d.]', '', str(value))
            if not cleaned:
                return None
            num = float(cleaned)
            return num if num > 0 else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def percentile(sorted_values: List[float], pct: float) -> float:
        """线性插值分位数（等价 numpy.percentile 默认法），输入须已升序"""
        n = len(sorted_values)
        if n == 0:
            raise ValueError("percentile 输入为空")
        if n == 1:
            return sorted_values[0]
        idx = (n - 1) * pct / 100.0
        lo = int(idx)
        hi = min(lo + 1, n - 1)
        frac = idx - lo
        return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * frac

    @classmethod
    def anchors_from_hist(cls, hist_ranks: List[float]) -> Optional[Dict[str, float]]:
        ranks = sorted([r for r in hist_ranks if r and r > 0])
        if not ranks:
            return None
        return {
            'p25': cls.percentile(ranks, 25),
            'p50': cls.percentile(ranks, 50),
            'p75': cls.percentile(ranks, 75),
        }

    @classmethod
    def probability_from_rank(cls, student_rank: float,
                              anchors: Optional[Dict[str, float]]) -> float:
        """
        位次 -> 概率的确定性映射（位次数值越小越靠前）：
          r <= P25          -> 0.90（优于历史 3/4 分位）
          P25 < r <= P50    -> 0.90 -> 0.70 线性
          P50 < r <= P75    -> 0.70 -> 0.40 线性
          r >  P75          -> 0.40 - 0.35*(r-P75)/P75，下限 0.05
        无锚点时返回中性 0.5（调用方必须同时给出低置信度与标注，不编造）。
        """
        if anchors is None:
            return cls.NO_DATA_PROBABILITY

        p25, p50, p75 = anchors['p25'], anchors['p50'], anchors['p75']

        if student_rank <= p25:
            return 0.90
        if student_rank <= p50 and p50 > p25:
            t = (student_rank - p25) / (p50 - p25)
            return 0.90 - 0.20 * t
        if student_rank <= p75 and p75 > p50:
            t = (student_rank - p50) / (p75 - p50)
            return 0.70 - 0.30 * t
        if student_rank <= p75:
            return 0.40
        decay = 0.35 * (student_rank - p75) / p75
        return max(0.05, 0.40 - decay)

    @classmethod
    def confidence_for_years(cls, years_used: int) -> float:
        return cls.CONFIDENCE_BY_YEARS.get(min(years_used, 3), 0.30)

    @classmethod
    def gradient_for_probability(cls, probability: float, thresholds: Dict) -> str:
        """按 settings 的 gradient_thresholds 定档；safe 上界为闭区间"""
        for key in ('rush', 'stable', 'safe'):
            band = thresholds.get(key)
            if not band:
                continue
            lo, hi = band.get('min', 0.0), band.get('max', 1.0)
            if key == 'safe':
                if probability >= lo:
                    return key
            elif lo <= probability < hi:
                return key
        return 'stable'

    def _collect_history(self, admission_major, year: int) -> Tuple[List[float], int]:
        """
        取近 LOOKBACK_YEARS 个不同年份的投档位次（目标年之前）。

        数据形态说明（2026-10-06 实测 dev 库确认）：
        每个"院校×专业×考生类别×年份"是独立的 AdmissionMajorCode 行，
        历年同口径 = 同大学 + 同专业目录 + 同考生类别 + 同考试类型（不限定 direction，
        避免院校项目逐年更名导致历史断档；direction 细分匹配留待 M2 数据契约阶段再定）。
        注：v1 FeatureEngineer 以单一 admission_major 行做历年过滤，恒为空转，此处修正。
        """
        code = admission_major.admission_code
        rows = AdmissionData.objects.filter(
            admission_major__admission_code__university_id=code.university_id,
            admission_major__major_id=admission_major.major_id,
            admission_major__candidate_type=admission_major.candidate_type,
            admission_major__admission_code__exam_type=code.exam_type,
            admission_major__admission_code__admission_year__lt=year
        ).exclude(admission_rank='').exclude(admission_rank__isnull=True).order_by(
            '-admission_major__admission_code__admission_year'
        ).values_list(
            'admission_rank',
            'admission_major__admission_code__admission_year'
        )

        selected_years = []
        hist_ranks = []
        for raw_rank, hist_year in rows:
            if hist_year is not None and hist_year not in selected_years:
                if len(selected_years) >= self.LOOKBACK_YEARS:
                    break
                selected_years.append(hist_year)
            parsed = self.parse_rank(raw_rank)
            if parsed is not None:
                hist_ranks.append(parsed)
        return hist_ranks, len(selected_years)

    def _is_current_year_available(self, admission_major, year: int) -> bool:
        return AdmissionData.objects.filter(
            admission_major=admission_major,
            admission_major__admission_code__admission_year=year
        ).exists()

    def _generate_cache_key(self, student_id, major_id, year, student_rank) -> str:
        return CacheManager.get_key(
            'ai_analysis', 'prediction',
            f'student-{student_id}:major-{major_id}:year-{year}:rank-{int(student_rank)}'
        )

    def predict(self, student_rank: float, admission_major, year: int,
                student_id=None) -> Dict:
        cache_key = self._generate_cache_key(student_id, admission_major.id, year, student_rank)
        if self.cache_enabled:
            cached_result = CacheManager.get(cache_key)
            if cached_result:
                logger.info("缓存命中，跳过规则计算", extra={'cache_key': cache_key})
                return cached_result

        hist_ranks, years_used = self._collect_history(admission_major, year)
        anchors = self.anchors_from_hist(hist_ranks)
        probability = self.probability_from_rank(student_rank, anchors)
        confidence = self.confidence_for_years(years_used)
        thresholds = self.config.get('gradient_thresholds', {})
        gradient = self.gradient_for_probability(probability, thresholds)
        scenario = 1 if self._is_current_year_available(admission_major, year) else 2

        result = {
            'probability': round(probability, 4),
            'gradient': gradient,
            'confidence': round(confidence, 4),
            'scenario': int(scenario),
            'model_version': self.RULE_VERSION,
            'hist_years_used': years_used,
            'rank_anchors': {k: round(v, 1) for k, v in anchors.items()} if anchors else None,
        }
        if anchors is None:
            result['note'] = '无历史投档位次数据，概率为中性占位值（不编造），请人工复核'

        if self.cache_enabled:
            timeout = settings.CACHE_TIMEOUT.get('ai_analysis', 7200)
            CacheManager.set(cache_key, result, timeout=timeout)
            logger.debug("预测结果已写入缓存", extra={'cache_key': cache_key, 'timeout': timeout})

        logger.info("位次区间规则预测完成", extra={
            'student_rank': student_rank,
            'admission_major_id': admission_major.id,
            'probability': result['probability'],
            'gradient': result['gradient'],
            'confidence': result['confidence'],
            'scenario': result['scenario'],
            'years_used': years_used
        })
        return result


class AdmissionProbabilityPredictor:
    """
    录取概率预测器（统一入口，v2：位次区间规则实现）

    保持 v1 对外契约不变：
    - predict() 签名与返回结构不变（probability/gradient/confidence/scenario/model_version）
    - gradient_label 中文标签仍由本入口类追加

    兼容两种调用风格：
    A. predict(student, admission_major, year)                     —— PlanGenerator / testscripts
    B. predict(score=..., rank=..., admission_major=..., year=...) —— AdmissionPredictionView / BatchPredictionView
    """

    def __init__(self):
        self.config = settings.AI_ANALYSIS_CONFIG.get('prediction', {})
        self._predictors = {}  # 按 考试类型_年份 缓存规则预测器实例（保持 v1 分实例结构）

        logger.info("AdmissionProbabilityPredictor 初始化完成", extra={
            'config_keys': list(self.config.keys()),
            'cache_size': len(self._predictors)
        })

    def _get_rule_predictor(self, exam_type: str, year) -> RankIntervalRulePredictor:
        predictor_key = f"{exam_type}_{year or 'current'}"
        if predictor_key not in self._predictors:
            logger.debug("初始化新的规则预测器实例", extra={'predictor_key': predictor_key})
            self._predictors[predictor_key] = RankIntervalRulePredictor(exam_type=exam_type)
        return self._predictors[predictor_key]

    def predict(self, student=None, admission_major=None, year=None,
                score=None, rank=None) -> Dict:
        if admission_major is None:
            raise ValueError("缺少招生专业（admission_major）")

        if student is not None:
            if rank is None:
                rank = getattr(student, 'rank', None)
            if score is None:
                score = getattr(student, 'score', None)

        student_rank = RankIntervalRulePredictor.parse_rank(rank)
        if student_rank is None:
            raise ValueError("考生缺少有效位次，无法执行位次区间预测")

        if year is None:
            code = getattr(admission_major, 'admission_code', None)
            year = code.admission_year if code else datetime.now().year
        year = int(year)

        exam_type = getattr(getattr(admission_major, 'admission_code', None), 'exam_type', 'GK') or 'GK'

        logger.info("开始执行录取概率预测（位次区间规则）", extra={
            'student_id': getattr(student, 'id', None),
            'admission_major_id': admission_major.id,
            'exam_type': exam_type,
            'year': year,
            'rank': student_rank,
        })

        predictor = self._get_rule_predictor(exam_type, year)
        result = predictor.predict(
            student_rank=student_rank,
            admission_major=admission_major,
            year=year,
            student_id=getattr(student, 'id', None)
        )

        gradient_labels = {
            'rush': '冲刺',
            'stable': '稳妥',
            'safe': '保底',
        }
        result['gradient_label'] = gradient_labels.get(result['gradient'], '未知')
        logger.debug("添加梯度中文标签", extra={'gradient': result['gradient'], 'label': result['gradient_label']})

        return result
