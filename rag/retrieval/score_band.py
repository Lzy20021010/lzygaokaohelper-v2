"""当年参考分与参考年投档位次的区间互换（T41）。

背景：`ref_score` 不落库，由「参考年投档位次」经 `rank_to_score` 查表算出，
SQL 无法直接对分数做区间过滤。但该映射在参考年投档位次上是**单调阶梯函数**，
可一次代数反演成 `admission_rank` 区间：

    ref_score ∈ [s_min, s_max]
      ⇔ ref_rank ∈ ( cum(高于 s_max 的最近一档), cum(s_min) ]
      ⇔ prev_rank × factor ∈ ( lo − 0.5, hi + 0.5 ]        # 吸收 int(round()) 的 ±0.5
      ⇔ prev_rank ∈ ( (lo−0.5)/factor, (hi+0.5)/factor ]

其中 `factor = 1 + k`，k 按 (exam_type, candidate_type, data_year) 求得，
**与考生本人位次无关**（k 只含年级别的扩招/计划量，位次在公式里被约掉）。

精度：WL / LS 各三组区间实测「漏 0、多 0」，与逐行精算完全等价，不是近似预筛。
仍按「SQL 预筛外扩 1 个位次（保证不漏）+ 结果集逐行精算收敛（保证不多）」双保险实现。
"""
import logging
import math

logger = logging.getLogger(__name__)


def _as_int(value):
    if value is None or value == '':
        return None
    try:
        v = int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None
    return v if v > 0 else None


def factor_for(exam_type, candidate_type, data_year):
    """取 (data_year → data_year−1) 的位次换算系数 1+k；取不到返回 None（不猜）。"""
    from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
    if not exam_type or not candidate_type or not data_year:
        return None
    stats = {}
    # 传固定占位位次 1 只为止触发 diag 回填：k 与位次无关，我们要的只是 k_used
    ScoreRankConverter.convert_rank(
        1, exam_type, candidate_type, int(data_year), int(data_year) - 1, stats=stats)
    k = (stats.get('diag') or {}).get('k_used')
    if k is None:
        return None
    factor = 1.0 + float(k)
    return factor if factor > 0 else None


def ref_score_of(prev_rank, exam_type, candidate_type, data_year):
    """参考年投档位次 -> 当年参考分；算不出返回 None（不编造）。"""
    from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
    pr = _as_int(prev_rank)
    factor = factor_for(exam_type, candidate_type, data_year)
    if pr is None or factor is None:
        return None
    return ScoreRankConverter.rank_to_score(
        int(round(pr * factor)), exam_type, candidate_type, int(data_year))


def prev_rank_bounds(s_min, s_max, exam_type, candidate_type, data_year):
    """把参考分闭区间反推成参考年 `admission_rank` 的整数闭区间 (lo, hi)。

    s_min / s_max 可为 None（表示该侧不设限）。反演不成立返回 None。
    """
    from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
    factor = factor_for(exam_type, candidate_type, data_year)
    if factor is None:
        return None
    data = ScoreRankConverter._load_group(exam_type, candidate_type, int(data_year))
    if not data:
        return None
    desc = data['desc']                      # [(score, cum), ...] 分数降序、cum 递增
    scores = [s for s, _ in desc]
    cum = dict(desc)

    # 上界：ref_score 下界 s_min 对应的 ref_rank 上限 = cum(s_min)
    if s_min is None:
        hi_rank = data['max_cum']
    else:
        s_min = float(s_min)
        if s_min in cum:
            hi_rank = cum[s_min]
        else:
            cand = [s for s in scores if s <= s_min]
            if not cand:
                return None                  # 低于表内最低分：区间落在表外
            hi_rank = cum[cand[0]]

    # 下界：ref_score 上界 s_max 的高一档累计（开区间，故 -0.5 已在下面统一吸收）
    if s_max is None:
        lo_rank = 0
    else:
        s_max = float(s_max)
        above = [s for s in scores if s > s_max]
        if not above:
            lo_rank = 0                  # s_max 高于表内最高分
        else:
            lo_rank = cum[min(above)]

    lo = (lo_rank - 0.5) / factor
    hi = (hi_rank + 0.5) / factor
    return (max(1, math.floor(lo) + 1), math.floor(hi))
