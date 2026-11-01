# -*- coding: utf-8 -*-
"""M4-3-OC-9a：考情参数纯算服务（只读）。

- 不写库、不加迁移、不改任何现有逻辑。
- 只输出「参数」，不做预测、不做承诺（规格 §六-3）。
- 算不出来 -> value=None + status + reason，禁止插值。
- 复用 OC-8 的 ScoreRankConverter._total/_jc_plan_total/_batch_line_rank（禁止重写）。
"""
import logging
from datetime import datetime, timezone

from django.db.models import Count, Avg  # noqa: F401（词 §3.1 模板 import，聚合走 Python 侧）

from core_data.models import AdmissionData, ScoreRankTable
from ai_analysis.services.ScoreRankConverter import ScoreRankConverter

logger = logging.getLogger(__name__)

# status 枚举（固定六个，禁自创）
S_COMPUTED    = 'computed'       # 本服务算出
S_NEEDS_MARK  = 'needs_mark'     # 需要标记/录入（库内暂无）
S_MANUAL      = 'manual'         # 必须顾问判断，本服务只占位
S_NOT_NEEDED  = 'not_needed'     # 本笔不需要（规格 §二 #7）
S_EXISTING    = 'existing'       # 已由既有逻辑承载，非年度参数
S_UNAVAILABLE = 'unavailable'    # 数据缺失/不适用，附 reason

_REASON_VE_NO_TABLE = 'VE 无一分一段表（BC-1/CF-1），本笔只做 GS'
_REASON_GK_NO_TABLE = '该年无一分一段表数据（GK 表覆盖 2021–2026）'

# #11 alt 候选口径：孤立尾部间隙阈值（分）。见 M4-3-OC-9b A' 词 §二
LOW_TAIL_GAP_THRESHOLD = 40


class ExamParamCalculator:
    """考情参数纯算服务（M4-3-OC-9a，规格 §二 14 项）。

    业务口径（词 §1，三条写死）：
      1. 只用报考年及之前的数据；报考年的 `AdmissionData` 只可作「计划/位次」输入，
         禁取其 lowest_score 作任何推断（词 §1-1、§5-8，OC-5 已定）。
      2. 不做预测、不做承诺；输出字段名只能是「参数」。
      3. 算不出来 -> value=None + status + reason，绝不插值、绝不猜。
    """

    SPEC_VERSION = 'oc9a-v1'

    # 文章对照值：只用于「打印偏差」，不作任何通过判据（数据会变，钉死会假红）
    ARTICLE_BENCH = {
        ('GK', 'WL', 2025): {'fj_pu_plan': 27917, 'jc_plan_delta': 12011, 'benke_plan_delta': 7582},
        ('GK', 'LS', 2025): {'fj_pu_plan': 8009},
        ('VE', 'GS', 2023): {'ve_pub_avg_score': 549, 've_pub_low_score': 450, 've_priv_low_score': 221},
        ('VE', 'GS', 2024): {'ve_pub_avg_score': 613, 've_pub_low_score': 566, 've_priv_low_score': 220},
        ('VE', 'GS', 2025): {'ve_pub_avg_score': 624, 've_pub_low_score': 584, 've_priv_low_score': 220},
    }

    # ---------- 工具 ----------

    @staticmethod
    def _parse(v):
        """CharField 数字解析：去逗号、去空白再 float；失败返回 None（计入跳过）。"""
        try:
            return float(str(v).replace(',', '').strip())
        except (TypeError, ValueError):
            return None

    @classmethod
    def _collect(cls, qs, field, positive=True):
        """取值列表 + 解析失败跳过计数。positive=True 时额外跳过 <=0 脏值（分数场景）。"""
        values, skipped = [], 0
        for v in qs.values_list(field, flat=True):
            f = cls._parse(v)
            if f is None or (positive and f <= 0):
                skipped += 1
                continue
            values.append(f)
        return values, skipped

    @classmethod
    def _school_level_agg(cls, qs, field, kind):
        """院校级口径：按 university 先聚合（mean/min）再聚合，返回 (值, 命中院校数)。"""
        uni = {}
        for u_id, v in qs.values_list('admission_major__admission_code__university_id', field):
            f = cls._parse(v)
            if f is None or f <= 0:
                continue
            uni.setdefault(u_id, []).append(f)
        groups = [g for g in uni.values() if g]
        if not groups:
            return None, 0
        inner = [sum(g) / len(g) for g in groups] if kind == 'mean' else [min(g) for g in groups]
        out = (sum(inner) / len(inner)) if kind == 'mean' else min(inner)
        return out, len(groups)

    @classmethod
    def _gap_trimmed_min(cls, lows_sorted, threshold=None):
        """孤立尾部分离：取最大间隙，若其超过阈值则返回切断后的最小值。

        返回 (gap_trimmed, excluded_values, gap_cut_at)
          gap_trimmed     int 分
          excluded_values list[float]  被剔除的原始值（升序，保留 2 位）
          gap_cut_at      [prev, next] 或 None
        """
        th = LOW_TAIL_GAP_THRESHOLD if threshold is None else threshold
        if not lows_sorted:
            return None, [], None
        if len(lows_sorted) < 2:
            return int(round(lows_sorted[0])), [], None
        # 最大间隙；并列最大值取最靠左（最小的 i），保证幂等
        k = 0
        max_gap = lows_sorted[1] - lows_sorted[0]
        for i in range(1, len(lows_sorted) - 1):
            g = lows_sorted[i + 1] - lows_sorted[i]
            if g > max_gap:
                max_gap = g
                k = i
        if max_gap > th:
            gap_trimmed = int(round(lows_sorted[k + 1]))
            excluded = [round(v, 2) for v in lows_sorted[:k + 1]]
            cut_at = [lows_sorted[k], lows_sorted[k + 1]]
            return gap_trimmed, excluded, cut_at
        return int(round(lows_sorted[0])), [], None

    @classmethod
    def _benke_row(cls, exam_type, candidate_type, year):
        """本科线标记行 (score, cumulative)；未标记返回 None。"""
        return (ScoreRankTable.objects
                .filter(exam_type=exam_type, candidate_type=candidate_type,
                        admission_year=year, batch_line='benke')
                .values_list('score', 'cumulative').first())

    # ---------- 主入口 ----------

    @classmethod
    def derive(cls, exam_type: str, candidate_type: str, year: int, ref_year: int = None,
           allow_ref_fallback: bool = False) -> dict:
        """算一份考情参数 JSON 报告（词 §3.1 derive 返回结构，键名固定）。

        返回：
          meta    spec_version/exam_type/candidate_type/year/ref_year/generated_at
          params  key -> {value, status, source, formula[, reason][, alt]}
          diag    k_plan/k_pop/k_suggest/k_used/k_mode/notes（#8 留痕）
          bench   文章逐项偏差对照 [{key, ours, article, delta, delta_pct}]
          missing value 为 None 的 key 列表
        """
        year = int(year)
        ref_year = int(ref_year) if ref_year is not None else year - 1
        is_gk = exam_type == 'GK'
        is_ve = exam_type == 'VE'

        params = {}
        diag = {'k_plan': None, 'k_pop': None, 'k_suggest': None,
                'k_used': None, 'k_mode': None, 'notes': {},
                'fallback_used': []}
        missing = []

        def put(key, value, status, source, formula, reason=None, alt=None):
            entry = {'value': value, 'status': status, 'source': source, 'formula': formula}
            if reason is not None:
                entry['reason'] = reason
            if alt is not None:
                entry['alt'] = alt
            params[key] = entry
            if value is None:
                missing.append(key)
            return entry

        def put_na(key, source='不适用', formula='-', reason=None):
            """写「该考试类型不适用」的键：状态 not_needed，且不计入 missing（不是数据缺失）。"""
            entry = {'value': None, 'status': S_NOT_NEEDED,
                     'source': source, 'formula': formula}
            if reason is not None:
                entry['reason'] = reason
            params[key] = entry
            return entry

        def note_skips(tag, skipped):
            if skipped > 0:
                diag['notes']['%s_skipped' % tag] = skipped

        has_cur = ScoreRankConverter.has_table(exam_type, candidate_type, year)
        has_ref = ScoreRankConverter.has_table(exam_type, candidate_type, ref_year)

        # ---------- #1 考生总人数 ----------
        if has_cur:
            put('total_candidates', ScoreRankConverter._total(exam_type, candidate_type, year),
                S_COMPUTED, 'ScoreRankTable 一分一段表（同源同表）',
                'max_cum（ScoreRankConverter._total）')
        elif is_ve:
            put_na('total_candidates', reason=_REASON_VE_NO_TABLE)
        else:
            put('total_candidates', None, S_UNAVAILABLE, 'ScoreRankTable 无该组数据', '-',
                reason=_REASON_GK_NO_TABLE)

        # ---------- #2/#3 本科线分数/位次（同源同表） ----------
        benke_row_cur = cls._benke_row(exam_type, candidate_type, year) if has_cur else None
        if not is_gk:
            put_na('benke_line_score', reason=_REASON_VE_NO_TABLE)
            put_na('benke_line_rank', reason=_REASON_VE_NO_TABLE)
        elif not has_cur:
            put('benke_line_score', None, S_UNAVAILABLE, 'ScoreRankTable 无该组数据', '-',
                reason=_REASON_GK_NO_TABLE)
            put('benke_line_rank', None, S_UNAVAILABLE, 'ScoreRankTable 无该组数据', '-',
                reason=_REASON_GK_NO_TABLE)
        elif benke_row_cur is None:
            reason = '本科批控制线未标记（运行 manage.py mark_batch_line 写入 batch_line="benke"）'
            put('benke_line_score', None, S_NEEDS_MARK, 'ScoreRankTable.batch_line',
                "filter(batch_line='benke').score", reason=reason)
            put('benke_line_rank', None, S_NEEDS_MARK, 'ScoreRankTable.batch_line',
                "同一行 cumulative（与 #2 同源同表）", reason=reason)
        else:
            put('benke_line_score', benke_row_cur[0], S_COMPUTED, 'ScoreRankTable.batch_line',
                "filter(batch_line='benke').score")
            put('benke_line_rank', benke_row_cur[1], S_COMPUTED, 'ScoreRankTable.batch_line',
                "同一行 cumulative（与 #2 同源同表）")

        # ---------- #4 本科批计划增量（相邻年本科线位次差） ----------
        if not is_gk:
            put_na('benke_plan_delta',
                   formula='_batch_line_rank(year) − _batch_line_rank(ref_year)',
                   reason=_REASON_VE_NO_TABLE)
        elif not has_cur or not has_ref:
            put('benke_plan_delta', None, S_UNAVAILABLE, 'ScoreRankConverter._batch_line_rank',
                '_batch_line_rank(year) − _batch_line_rank(ref_year)',
                reason=_REASON_GK_NO_TABLE)
        else:
            r_year = ScoreRankConverter._batch_line_rank(exam_type, candidate_type, year)
            r_ref = ScoreRankConverter._batch_line_rank(exam_type, candidate_type, ref_year)
            if r_year is not None and r_ref is not None:
                put('benke_plan_delta', r_year - r_ref, S_COMPUTED,
                    'ScoreRankConverter._batch_line_rank（OC-8 同源同表）',
                    '_batch_line_rank(year) − _batch_line_rank(ref_year)')
            else:
                missing_years = [y for y, r in ((year, r_year), (ref_year, r_ref)) if r is None]
                put('benke_plan_delta', None, S_NEEDS_MARK, 'ScoreRankConverter._batch_line_rank',
                    '_batch_line_rank(year) − _batch_line_rank(ref_year)',
                    reason='本科线位次缺失（%s 未标记 batch_line="benke"）' % missing_years)

        # ---------- #5 省内公办计划（不含 education_level='JC'） ----------
        fj_formula = ("SUM(planned_enrollment) WHERE exam_type/ct/year + "
                      "school_nature='PU' + region='福建'（不得加 education_level='JC'）")
        if not is_gk:
            put_na('fj_pu_plan', formula=fj_formula,
                   reason='省内公办计划（P_fj_pu）为 GK（WL/LS）口径，VE 不适用')
        else:
            qs_fj = (AdmissionData.objects
                     .filter(admission_major__admission_code__exam_type=exam_type,
                             admission_major__candidate_type=candidate_type,
                             admission_major__admission_code__admission_year=year,
                             admission_major__admission_code__university__school_nature='PU',
                             admission_major__admission_code__university__region='福建'))
            vals, skipped = cls._collect(qs_fj, 'planned_enrollment', positive=False)
            note_skips('fj_pu_plan', skipped)
            src = 'AdmissionData 聚合（命中 %d 行 / 跳过 %d 行）' % (len(vals), skipped)
            if vals:
                put('fj_pu_plan', int(round(sum(vals))), S_COMPUTED, src, fj_formula)
            else:
                put('fj_pu_plan', None, S_UNAVAILABLE, src, fj_formula,
                    reason='库内无匹配计划行（GK %s %d 省内公办计划）' % (candidate_type, year))

        # ---------- #6 专科批总计划 + 增量（含 education_level='JC'） ----------
        jc_formula = '_jc_plan_total(exam_type, ct, year)（内含 education_level="JC"）'
        if not is_gk:
            put_na('jc_plan_total', formula=jc_formula,
                   reason='专科批总计划（P_jc）为 GK（WL/LS）口径，VE 不适用')
            put_na('jc_plan_delta',
                   formula='_jc_plan_total(year) − _jc_plan_total(ref_year)',
                   reason='专科批总计划（P_jc）为 GK（WL/LS）口径，VE 不适用')
        else:
            v_year = ScoreRankConverter._jc_plan_total(exam_type, candidate_type, year)
            v_ref = ScoreRankConverter._jc_plan_total(exam_type, candidate_type, ref_year)
            if v_year is not None:
                put('jc_plan_total', int(round(v_year)), S_COMPUTED,
                    'ScoreRankConverter._jc_plan_total（OC-8）', jc_formula)
            else:
                put('jc_plan_total', None, S_UNAVAILABLE, 'ScoreRankConverter._jc_plan_total',
                    jc_formula, reason='库内无专科批计划数据（GK %s %d）' % (candidate_type, year))
            if v_year is not None and v_ref is not None:
                put('jc_plan_delta', int(round(v_year - v_ref)), S_COMPUTED,
                    'ScoreRankConverter._jc_plan_total（OC-8）',
                    '_jc_plan_total(year) − _jc_plan_total(ref_year)')
            else:
                put('jc_plan_delta', None, S_UNAVAILABLE, 'ScoreRankConverter._jc_plan_total',
                    '_jc_plan_total(year) − _jc_plan_total(ref_year)',
                    reason='任一参考年缺专科批计划数据')

        # ---------- #7 上年二征降分计划（本笔不需要） ----------
        put('second_round_plan_delta', None, S_NOT_NEEDED, '规格 §二 #7（K-2 已否决）', '-',
            reason='规格 §二 #7：仅「公办双线」用，而 K-2 已否决')

        # ---------- #8 换算系数 k（复用 OC-8 convert_rank 的 diag，不重写公式） ----------
        st = {}
        ScoreRankConverter.convert_rank(1, exam_type, candidate_type, year, ref_year, stats=st)
        dg = st.get('diag') or {}
        k_used = dg.get('k_used')
        degenerate = bool(st.get('no_batch_line')) and bool(st.get('no_plan'))
        if dg and degenerate:
            k_pop = dg.get('k_pop')
            if k_pop is None:
                put('k_conversion', None, S_NEEDS_MARK,
                    "ScoreRankConverter.convert_rank(stats['diag'])",
                    '两分量同缺 ⇒ k_plan 不可用；人数项亦不可得',
                    reason='本科线位次与专科批计划双缺，且考生人数项不可得，须顾问人工审定')
                dg['k_mode'] = 'pop_only'
                dg['k_used'] = None
            else:
                _e = put('k_conversion', round(k_pop, 6), S_NEEDS_MARK,
                         "ScoreRankConverter.convert_rank(stats['diag'])['k_pop']",
                         'k_pop = (T(报考年) − T(参考年)) / T(参考年)（两分量同缺时退人数项，须审定）',
                         reason='本科线位次与专科批计划双缺，k_plan 不可用；已退考生人数项，须顾问审定后方可用于生产换算')
                _e['k_mode'] = 'pop_only'
                _e['k_plan'] = round(dg.get('k_plan') or 0.0, 6)   # 保留 0.0 供审计对照
                dg['k_mode'] = 'pop_only'                          # :250-252 会把它回填进 diag
                dg['k_used'] = round(k_pop, 6)
                diag['notes']['k_fallback'] = 'pop_only'           # 写 derive 自己的 diag['notes']
        elif dg:
            put('k_conversion', round(k_used, 6), S_COMPUTED,          # 以下原样，勿改
                "ScoreRankConverter.convert_rank(stats['diag'])",
                'convert_rank(rank=1, from=year, to=ref_year) ⇒ diag["k_used"]（返回 rank 丢弃，k 与 rank 无关）')
        elif is_ve:
            put_na('k_conversion',
                   formula='convert_rank(rank=1, from=year, to=ref_year) ⇒ diag["k_used"]',
                   reason='换算系数不可得（VE 无一分一段表／跨两年以上／无表）')
        else:
            put('k_conversion', None, S_UNAVAILABLE, 'ScoreRankConverter.convert_rank',
                'convert_rank(rank=1, from=year, to=ref_year) ⇒ diag["k_used"]',
                reason='换算系数不可得（VE 无一分一段表／跨两年以上／无表）')
        for key in ('k_plan', 'k_pop', 'k_suggest', 'k_used', 'k_mode'):
            v = dg.get(key)
            diag[key] = round(v, 6) if isinstance(v, (int, float)) else v
        for _k, _v in st.items():
            if _k != 'diag':
                diag['notes'][_k] = _v
        # ---------- #9 公办常规线位次（顾问经验，本笔只占位） ----------
        put('pub_regular_rank', None, S_MANUAL, '规格 §七-2（顾问凭经验估算）', '-',
            reason='该量为顾问凭经验估算，9a 无可靠公式，不得编造')

        # ---------- #10/#11/#12 VE 投档分（仅 VE；非 GS 若库内有值也可算，判据 10） ----------
        ve_base = None
        if is_ve:
            ve_base = (AdmissionData.objects
                       .filter(admission_major__admission_code__exam_type='VE',
                               admission_major__candidate_type=candidate_type,
                               admission_major__admission_code__admission_year=year))

        # #10 VE 公办平均投档分（专业级 mean；alt.school_level 院校级先均再均）
        avg_formula = ("AVG(average_score) WHERE VE+ct+year + school_nature='PU'"
                       "（每值先 float 再平均，禁先取整）")
        if not is_ve:
            put_na('ve_pub_avg_score', formula=avg_formula,
                   reason='VE 公办平均投档分口径，GK 不适用')
        else:
            qs_pu = ve_base.filter(admission_major__admission_code__university__school_nature='PU')
            avgs, skipped = cls._collect(qs_pu, 'average_score', positive=True)
            note_skips('ve_pub_avg_score', skipped)
            if avgs:
                sl_mean, _n = cls._school_level_agg(qs_pu, 'average_score', 'mean')
                put('ve_pub_avg_score', round(sum(avgs) / len(avgs), 2), S_COMPUTED,
                    'AdmissionData 聚合（专业级命中 %d 行 / 跳过 %d 行）' % (len(avgs), skipped),
                    avg_formula,
                    alt={'school_level': round(sl_mean, 2) if sl_mean is not None else None})
            else:
                put('ve_pub_avg_score', None, S_UNAVAILABLE,
                    'AdmissionData 聚合（命中 0 行 / 跳过 %d 行）' % skipped, avg_formula,
                    reason='库内无数据（VE %s %d 公办平均分）' % (candidate_type, year))

        # #11 VE 公办最低投档分（专业级 min；alt.school_min / alt.p5_trimmed 三口径）
        low_formula = "MIN(lowest_score) WHERE VE+ct+year + school_nature='PU'"
        if not is_ve:
            put_na('ve_pub_low_score', formula=low_formula,
                   reason='VE 公办最低投档分口径，GK 不适用')
        else:
            qs_pu = ve_base.filter(admission_major__admission_code__university__school_nature='PU')
            lows, skipped = cls._collect(qs_pu, 'lowest_score', positive=True)
            note_skips('ve_pub_low_score', skipped)
            if lows:
                lows_sorted = sorted(lows)
                n_remove = int(round(len(lows) * 0.05))
                sl_min, _n = cls._school_level_agg(qs_pu, 'lowest_score', 'min')
                p5 = (lows_sorted[n_remove] if n_remove < len(lows) else lows_sorted[0])
                gt, excl, cut_at = cls._gap_trimmed_min(lows_sorted)
                put('ve_pub_low_score', int(round(lows_sorted[0])), S_COMPUTED,
                    'AdmissionData 聚合（命中 %d 行 / 跳过 %d 行）' % (len(lows), skipped),
                    low_formula,
                    alt={'school_min': int(round(sl_min)) if sl_min is not None else None,
                         'p5_trimmed': int(round(p5)),
                         'gap_trimmed': gt,
                         'gap_threshold': LOW_TAIL_GAP_THRESHOLD,
                         'excluded_values': excl,
                         'gap_cut_at': cut_at})
            else:
                put('ve_pub_low_score', None, S_UNAVAILABLE,
                    'AdmissionData 聚合（命中 0 行 / 跳过 %d 行）' % skipped, low_formula,
                    reason='库内无数据（VE %s %d 公办最低分）' % (candidate_type, year))

        # #12 VE 民办最低投档分
        priv_formula = "MIN(lowest_score) WHERE VE+ct+year + school_nature='PR'"
        if not is_ve:
            put_na('ve_priv_low_score', formula=priv_formula,
                   reason='VE 民办最低投档分口径，GK 不适用')
        else:
            qs_pr = ve_base.filter(admission_major__admission_code__university__school_nature='PR')
            lows, skipped = cls._collect(qs_pr, 'lowest_score', positive=True)
            note_skips('ve_priv_low_score', skipped)
            if lows:
                put('ve_priv_low_score', int(round(min(lows))), S_COMPUTED,
                    'AdmissionData 聚合（命中 %d 行 / 跳过 %d 行）' % (len(lows), skipped),
                    priv_formula)
            else:
                put('ve_priv_low_score', None, S_UNAVAILABLE,
                    'AdmissionData 聚合（命中 0 行 / 跳过 %d 行）' % skipped, priv_formula,
                    reason='库内无数据（VE %s %d 民办最低分）' % (candidate_type, year))

        # ---------- #13 分层边界（非年度参数，既有逻辑承载） ----------
        put('tier_boundary', None, S_EXISTING, 'PlanGenerator/DeltaSafeMin（OC-2/OC-6）', '-',
            reason='分层边界逐考生由 DeltaSafeMin + d_safe 计算，不是年度参数')

        # ---------- #14 考生人数变化项 k_pop（取自 #8 diag，只作建议默认不并入） ----------
        if dg.get('k_pop') is not None:
            put('k_pop', round(dg['k_pop'], 6), S_COMPUTED,
                "ScoreRankConverter.convert_rank diag['k_pop']",
                '取自 #8 的 diag["k_pop"]（文章作者按年判断是否并入，默认不并入，只作建议）')
        elif is_ve:
            put_na('k_pop', formula='同 #8', reason='换算系数不可得（同 #8）')
        else:
            put('k_pop', None, S_UNAVAILABLE,
                "ScoreRankConverter.convert_rank diag['k_pop']", '同 #8',
                reason='换算系数不可得（同 #8）')


        # ---------- M4-3-OC-9b：报考年数据未公布时，按 Lzy 裁决「沿用参考年数据并明示」顶替 ----------
        # 只顶「水平量」；增量量（benke_plan_delta/jc_plan_delta）严禁顶替（见词 §2 B-2）
        FALLBACK_KEYS = ('benke_line_score', 'benke_line_rank', 'jc_plan_total', 'fj_pu_plan',
                         've_pub_avg_score', 've_pub_low_score', 've_priv_low_score')
        if allow_ref_fallback and ref_year != year:
            need = [k for k in FALLBACK_KEYS if k in params and params[k]['value'] is None]
            if need:
                _ref = cls.derive(exam_type, candidate_type, ref_year, ref_year - 1,
                                  allow_ref_fallback=False)          # 递归关掉，防链式顶替
                for _k in need:
                    _rp = _ref['params'].get(_k)
                    if not _rp or _rp['value'] is None:
                        continue
                    _e = params[_k]
                    _e['value'] = _rp['value']
                    _e['status'] = S_NEEDS_MARK
                    _e['source'] = 'ref_year 顶替（%d 年值）：%s' % (ref_year, _rp['source'])
                    _e['source_year'] = ref_year
                    _e['fallback'] = True
                    _e['reason'] = ('报考年 %d 该量未公布/不可得，按 Lzy 2026-10-25 裁决'
                                    '「沿用参考年数据并明示」暂用 %d 年值，须顾问审定' % (year, ref_year))
                    if _k in missing:
                        missing.remove(_k)
                    diag.setdefault('fallback_used', []).append(_k)
        # ---------- 文章逐项偏差对照（bench） ----------
        bench = []
        article = cls.ARTICLE_BENCH.get((exam_type, candidate_type, year), {})
        for key, article_val in article.items():
            ours = params[key]['value'] if key in params else None
            delta = delta_pct = None
            if ours is not None and article_val is not None:
                delta = round(float(ours) - float(article_val), 4)
                if abs(delta - round(delta)) < 1e-9:
                    delta = int(round(delta))
                if article_val:
                    delta_pct = round((float(ours) - float(article_val)) / float(article_val) * 100, 4)
            bench.append({'key': key, 'ours': ours, 'article': article_val,
                          'delta': delta, 'delta_pct': delta_pct})

        return {
            'meta': {
                'spec_version': cls.SPEC_VERSION,
                'exam_type': exam_type,
                'candidate_type': candidate_type,
                'year': year,
                'ref_year': ref_year,
                'generated_at': datetime.now(timezone.utc).isoformat(timespec='seconds'),
            },
            'params': params,
            'diag': diag,
            'bench': bench,
            'missing': missing,
        }
