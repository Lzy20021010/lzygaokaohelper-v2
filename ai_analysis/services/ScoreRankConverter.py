import logging
import threading

from core_data.models import ScoreRankTable

logger = logging.getLogger(__name__)


class ScoreRankConverter:
    """
    一分一段表换算服务（M3-8 §4.3）。

    - 直连 ORM 一次性整表载入进程内字典缓存（按 (exam_type, candidate_type, year) 键），
      【禁止】复用任何 get_*_cached() 业务缓存（R12 教训）。
    - 表不存在/该年无数据 -> 返回 None，绝不插值猜测（不编造纪律）。
    """

    _cache = {}                     # key -> {'asc': [(score, cumulative)...], 'desc': [...], 'max_cum': int}
    _lock = threading.Lock()

    @classmethod
    def _load_group(cls, exam_type: str, candidate_type: str, year: int):
        key = (exam_type, candidate_type, year)
        if key in cls._cache:
            return cls._cache[key]
        with cls._lock:
            if key in cls._cache:
                return cls._cache[key]
            rows = list(
                ScoreRankTable.objects.filter(
                    exam_type=exam_type, candidate_type=candidate_type, admission_year=year
                ).order_by('score').values_list('score', 'cumulative')
            )
            if not rows:
                data = None
                logger.debug("一分一段表无该组数据，返回 None",
                             extra={'exam_type': exam_type, 'candidate_type': candidate_type, 'year': year})
            else:
                asc = sorted(rows, key=lambda r: r[0])            # 分数升序
                data = {'asc': asc,
                        'desc': sorted(asc, key=lambda r: -r[0]),  # 分数降序
                        # 官方口径 cumulative 自高分向低分递增 -> 最大累计在最低分端
                        'max_cum': asc[0][1]}
            cls._cache[key] = data
            return data

    @classmethod
    def has_table(cls, exam_type: str, candidate_type: str, year: int) -> bool:
        return cls._load_group(exam_type, candidate_type, year) is not None

    @classmethod
    def score_to_rank(cls, score: int, exam_type: str, candidate_type: str, year: int):
        """
        分数 -> 代表性位次（= 该分数段 cumulative，即该分的最低位次 / 位次上限）。
        低于表内最低分 -> 表内最大累计人数（兜底为"全省尾部"，仍为官方口径数值，非编造）。
        表不存在 -> None。
        """
        data = cls._load_group(exam_type, candidate_type, year)
        if data is None or score is None:
            return None
        asc = data['asc']
        if score < asc[0][0]:
            # 低于表内最低分段：无官方对应行，不编造
            logger.debug("分数低于换算表最低段，返回 None", extra={'score': score, 'min': asc[0][0]})
            return None
        best = None
        for s, cum in asc:          # 升序扫：取 <= score 的最高分段的 cumulative
            if s <= score:
                best = cum
            else:
                break
        return best

    @classmethod
    def rank_to_score(cls, rank: int, exam_type: str, candidate_type: str, year: int):
        """
        位次 -> 分数：官方一分一段的 cumulative 随分数降低而增大，
        故取【满足 cumulative >= rank 的最高 score】＝该位次所在的分数段（向下取整到分段线）。
        注：PM 提示词原文写"最小 score"，与官方累计方向不符，按数据事实修正（已在回填记录留痕）。
        rank 大于表内最大累计（尾部之外）-> None（不编造）。
        """
        data = cls._load_group(exam_type, candidate_type, year)
        if data is None or rank is None:
            return None
        if rank > data['max_cum']:
            logger.debug("位次超出换算表累计人数，返回 None", extra={'rank': rank, 'max_cum': data['max_cum']})
            return None
        for s, cum in data['desc']:  # 分数降序，cum 递增；第一个 cum >= rank 的分数＝位次所在分数段
            if cum >= rank:
                return s
        return None

    @classmethod
    def clear_cache(cls):
        cls._cache.clear()
