# -*- coding: utf-8 -*-
"""M4-3-OC-9a：考情参数纯算服务（只读）。

- 不写库、不加迁移、不改任何现有逻辑。
- 只输出「参数」，不做预测、不做承诺（规格 §六-3）。
- 算不出来 -> value=None + status，禁止插值。
- 复用 OC-8 的 ScoreRankConverter._total/_jc_plan_total/_batch_line_rank（禁止重写）。
"""
import logging

from common.province import province_label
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
S_UNAVAILABLE = 'unavailable'    # 数据缺失/不适用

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
      3. 算不出来 -> value=None + status，绝不插值、绝不猜。
    """

    SPEC_VERSION = 'oc9a-v1'

    # 文章对照值：只用于「打印偏差」，不作任何通过判据（数据会变，钉死会假红）
    ARTICLE_BENCH = {
        ('GK', 'WL', 2025): {'fj_pu_plan': 27917, 'jc_plan_delta': 12011, 'benke_plan_delta': 7582},
        ('GK', 'LS', 2025): {'fj_pu_plan': 8009},
        ('VE', 'GS', 2023): {'ve_pub_avg_score': 549, 've_pub_low_score': 450},
        ('VE', 'GS', 2024): {'ve_pub_avg_score': 613, 've_pub_low_score': 566},
        ('VE', 'GS', 2025): {'ve_pub_avg_score': 624, 've_pub_low_score': 584},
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
    def _benke_row(cls, exam_type, candidate_type, year, province='FJ'):
        """本科线标记行 (score, cumulative)；未标记返回 None。"""
        return (ScoreRankTable.objects
                .filter(province=province, exam_type=exam_type, candidate_type=candidate_type,
                        admission_year=year, batch_line='BK')
                .values_list('score', 'cumulative').first())

    # ---------- UAT-M：公办三线（常规 / 实际最低 / 历史最低参考） ----------

    @classmethod
    def _eff(cls, exam_type, candidate_type, year, key):
        """读该键生效值：审定优先，否则建议值；无行返回 None（禁抛异常）。"""
        from workflow.models import ExamYearParam as _E
        row = _E.objects.filter(exam_type=exam_type, candidate_type=candidate_type,
                                admission_year=year, param_key=key).first()
        return row.effective_value if row is not None else None

    @classmethod
    def _eff_reviewed(cls, exam_type, candidate_type, year, key):
        """只读审定值：该行未审定返回 None。

        🔴 UAT-N：`_eff` 会回落到库内**陈旧建议值**；递推类计算（pub_low）必须用本方法，
           否则"本次未重算的上年建议值"会污染当年建议值，破坏可复现性。
        """
        from workflow.models import ExamYearParam as _E
        row = _E.objects.filter(exam_type=exam_type, candidate_type=candidate_type,
                                admission_year=year, param_key=key).first()
        if row is not None and row.status == _E.STATUS_REVIEWED:
            return row.reviewed_value
        return None

    @classmethod
    @staticmethod
    def _region_label(province):
        """省份缩略名 → 院校所在地中文（仅 University.region 维度使用）。"""
        return province_label(province) or '福建'

    @classmethod
    def _fj_pu_plan(cls, exam_type, candidate_type, year, province='FJ'):
        """省内公办计划（PU ＋ 本省院校，**不限学历层次**）。返回 (值, 命中行数, 跳过行数)。"""
        qs = (AdmissionData.objects
              .filter(admission_major__admission_code__exam_type=exam_type,
                      admission_major__candidate_type=candidate_type,
                      admission_major__admission_code__admission_year=year,
                      admission_major__admission_code__province=province,
                      admission_major__admission_code__university__school_nature='PU',
                      admission_major__admission_code__university__region=cls._region_label(province)))
        vals, skipped = cls._collect(qs, 'planned_enrollment', positive=False)
        if not vals:
            return None, 0, skipped
        return sum(vals), len(vals), skipped

    @classmethod
    def _pub_regular(cls, exam_type, candidate_type, year, province='FJ'):
        """公办常规线位次 = 本科线位次 + 省内公办计划 − 前一年度本科批第二次征求志愿计划。

        🔴 UAT-N（Lzy 2026-11-08）：二征参数为本年度参数，本年度常规线消费的是 year-1 那一行；
           该参数未录入时按 0 计（"一般取建议值0"），不再降级 needs_mark。
        返回 (value, source, status)；本科线位次或计划缺失 ⇒ value=None + unavailable。
        """
        benke = cls._eff(exam_type, candidate_type, year, 'benke_line_rank')
        if benke is None:
            benke = ScoreRankConverter._batch_line_rank(exam_type, candidate_type, year, province=province)
        plan, nrow, _sk = cls._fj_pu_plan(exam_type, candidate_type, year, province=province)
        plan_src = '省内公办计划 %d（AdmissionData %d 行）' % (int(round(plan)), nrow) if plan else ''
        if not plan:
            # 🔴 UAT-N：当年录取/计划明细未导入时，回退已审定的 fj_pu_plan（建议值不再是空）
            _p = cls._eff_reviewed(exam_type, candidate_type, year, 'fj_pu_plan')
            if _p is not None:
                plan = float(_p)
                plan_src = '省内公办计划 %d（取已审定 fj_pu_plan）' % int(round(plan))
        if benke is None or not plan:
            return None, ('本科线位次或省内公办计划缺失（命中 %d 行）' % nrow), S_UNAVAILABLE
        sec_prev = cls._eff(exam_type, candidate_type, year - 1, 'second_round_plan_delta')
        sec_used = 0 if sec_prev is None else sec_prev
        src = ('本科线位次 %d + %s − 前一年度本科批第二次征求志愿计划 %s'
               % (int(benke), plan_src, sec_used))
        if sec_prev is None:
            src += '（%d 年该参数未录入，按 0 计）' % (year - 1)
        return int(round(benke + plan - sec_used)), src, S_COMPUTED

    @classmethod
    def _pub_actual_low(cls, exam_type, candidate_type, year, province='FJ'):
        """实际录取最低位次：省内公办专科(PU＋本省院校+JC) 剔 target_region 非空后的最低分 → 位次。

        返回 (value, source, status)。分数低于表内最低段 ⇒ 位次 None ⇒ unavailable（不编造）。
        """
        from django.db.models import Q
        qs = (AdmissionData.objects
              .filter(admission_major__admission_code__exam_type=exam_type,
                      admission_major__candidate_type=candidate_type,
                      admission_major__admission_code__admission_year=year,
                      admission_major__admission_code__province=province,
                      admission_major__admission_code__university__school_nature='PU',
                      admission_major__admission_code__university__region=cls._region_label(province),
                      admission_major__admission_code__university__education_level='JC')
              .filter(Q(admission_major__target_region='') |
                      Q(admission_major__target_region__isnull=True)))
        lows, skipped = cls._collect(qs, 'lowest_score', positive=True)
        if not lows:
            return None, ('AdmissionData 命中 0 行 / 跳过 %d 行' % skipped), S_UNAVAILABLE
        score = int(round(min(lows)))
        rank = ScoreRankConverter.score_to_rank(score, exam_type, candidate_type, year, province=province)
        if rank is None:
            return None, ('最低分 %d 低于该年一分一段表最低段，无官方位次' % score), S_UNAVAILABLE
        src = ('省内公办专科 %d 行（剔定向 %d 行跳过）最低分 %d → 位次 %d'
               % (len(lows), skipped, score, int(rank)))
        return int(rank), src, S_COMPUTED

    # ---------- 主入口 ----------

    @classmethod
    def derive(cls, exam_type: str, candidate_type: str, year: int, ref_year: int = None,
               province: str = 'FJ') -> dict:
        """算一份考情参数 JSON 报告（词 §3.1 derive 返回结构，键名固定）。

        返回：
          meta    spec_version/exam_type/candidate_type/year/ref_year/generated_at
          params  key -> {value, status, source}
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
        # UAT-I 联动：同组合（year/ref_year 两年）依赖参数审定值注入，k 重算以审定值为准
        from workflow.models import ExamYearParam as _EYP
        _dep_rows = _EYP.objects.filter(
            exam_type=exam_type, candidate_type=candidate_type,
            admission_year__in=(year, ref_year),
            param_key__in=('total_candidates', 'benke_line_rank', 'jc_plan_total',
                           'k_plan_benke', 'k_plan_zhuanke', 'jc_plan_delta'),
            status=_EYP.STATUS_REVIEWED,
        ).exclude(reviewed_value=None)
        dep_overrides = {(r.param_key, r.admission_year): r.reviewed_value for r in _dep_rows}

        def put(key, value, status, source):
            entry = {'value': value, 'status': status, 'source': source}
            params[key] = entry
            if value is None:
                missing.append(key)
            return entry

        def put_na(key, source='不适用'):
            """写「该考试类型不适用」的键：状态 not_needed，且不计入 missing（不是数据缺失）。"""
            entry = {'value': None, 'status': S_NOT_NEEDED, 'source': source}
            params[key] = entry
            return entry

        def note_skips(tag, skipped):
            if skipped > 0:
                diag['notes']['%s_skipped' % tag] = skipped

        has_cur = ScoreRankConverter.has_table(exam_type, candidate_type, year, province=province)
        has_ref = ScoreRankConverter.has_table(exam_type, candidate_type, ref_year, province=province)

        # ---------- #1 考生总人数 ----------
        if has_cur:
            put('total_candidates', ScoreRankConverter._total(exam_type, candidate_type, year, province=province),
                S_COMPUTED, 'ScoreRankTable 一分一段表（同源同表）')
        elif is_ve:
            put_na('total_candidates')
        else:
            put('total_candidates', None, S_UNAVAILABLE, 'ScoreRankTable 无该组数据')

        # ---------- #2/#3 本科线分数/位次（同源同表） ----------
        benke_row_cur = cls._benke_row(exam_type, candidate_type, year, province=province) if has_cur else None
        if not is_gk:
            put_na('benke_line_score')
            put_na('benke_line_rank')
        elif not has_cur:
            put('benke_line_score', None, S_UNAVAILABLE, 'ScoreRankTable 无该组数据')
            put('benke_line_rank', None, S_UNAVAILABLE, 'ScoreRankTable 无该组数据')
        elif benke_row_cur is None:
            put('benke_line_score', None, S_NEEDS_MARK, 'ScoreRankTable.batch_line')
            put('benke_line_rank', None, S_NEEDS_MARK, 'ScoreRankTable.batch_line')
        else:
            put('benke_line_score', benke_row_cur[0], S_COMPUTED, 'ScoreRankTable.batch_line')
            put('benke_line_rank', benke_row_cur[1], S_COMPUTED, 'ScoreRankTable.batch_line')

        # ---------- #4 本科批计划增量（相邻年本科线位次差） ----------
        if not is_gk:
            put_na('benke_plan_delta')
        elif not has_cur or not has_ref:
            put('benke_plan_delta', None, S_UNAVAILABLE, 'ScoreRankConverter._batch_line_rank')
        else:
            r_year = ScoreRankConverter._batch_line_rank(exam_type, candidate_type, year, province=province)
            r_ref = ScoreRankConverter._batch_line_rank(exam_type, candidate_type, ref_year, province=province)
            if r_year is not None and r_ref is not None:
                put('benke_plan_delta', r_year - r_ref, S_COMPUTED,
                    'ScoreRankConverter._batch_line_rank（OC-8 同源同表）')
            else:
                put('benke_plan_delta', None, S_NEEDS_MARK, 'ScoreRankConverter._batch_line_rank')

        # ---------- #5 省内公办计划（不含 education_level='JC'） ----------
        if not is_gk:
            put_na('fj_pu_plan')
        else:
            qs_fj = (AdmissionData.objects
                     .filter(admission_major__admission_code__exam_type=exam_type,
                             admission_major__candidate_type=candidate_type,
                             admission_major__admission_code__admission_year=year,
                             admission_major__admission_code__province=province,
                             admission_major__admission_code__university__school_nature='PU',
                             admission_major__admission_code__university__region=cls._region_label(province)))
            vals, skipped = cls._collect(qs_fj, 'planned_enrollment', positive=False)
            note_skips('fj_pu_plan', skipped)
            src = 'AdmissionData 聚合（命中 %d 行 / 跳过 %d 行）' % (len(vals), skipped)
            if vals:
                put('fj_pu_plan', int(round(sum(vals))), S_COMPUTED, src)
            else:
                put('fj_pu_plan', None, S_UNAVAILABLE, src)

        # ---------- #6 专科批总计划 + 增量（含 education_level='JC'） ----------
        if not is_gk:
            put_na('jc_plan_total')
            put_na('jc_plan_delta')
        else:
            v_year = ScoreRankConverter._jc_plan_total(exam_type, candidate_type, year, province=province)
            v_ref = ScoreRankConverter._jc_plan_total(exam_type, candidate_type, ref_year, province=province)
            if v_year is not None:
                put('jc_plan_total', int(round(v_year)), S_COMPUTED,
                    'ScoreRankConverter._jc_plan_total（按招生批次汇总）')
            else:
                put('jc_plan_total', None, S_UNAVAILABLE, 'ScoreRankConverter._jc_plan_total')
            if v_year is not None and v_ref is not None:
                put('jc_plan_delta', int(round(v_year - v_ref)), S_COMPUTED,
                    'ScoreRankConverter._jc_plan_total（按招生批次汇总）')
            else:
                put('jc_plan_delta', None, S_UNAVAILABLE, 'ScoreRankConverter._jc_plan_total')

        # ---------- #7 本科批第二次征求志愿计划（UAT-N：本年度参数，下一年度消费） ----------
        # 🔴 语义：本行(year) 存「year 年普通类本科批第二次征求志愿计划数」；
        #    year 年常规线扣减的是 year-1 那一行（见 _pub_regular）。
        # 🔴 数据源：库内无任何可算字段（AdmissionCode 无征求批次），只能人工录入审定值；
        #    未录入时建议值按 0（Lzy 2026-11-08：「一般取建议值0」）。
        if not is_gk:
            put_na('second_round_plan_delta')
        else:
            put('second_round_plan_delta', 0, S_MANUAL,
                '人工录入：本年度普通类本科批第二次征求志愿计划数（库内无源；未录入按建议值 0）')

        # ---------- #8 换算系数 k（复用 OC-8 convert_rank 的 diag，不重写公式） ----------
        # 🔴 UAT-N-FE6：专科项改用「专科批招生计划增量」生效值（审定优先，否则本次实算），
        #    与本科项同口径（增量 ÷ T），不再用两年 total 相减（2026 两值审定后不自洽）。
        _jc_delta_eff = dep_overrides.get(('jc_plan_delta', year))
        if _jc_delta_eff is None:
            _jc_delta_eff = params.get('jc_plan_delta', {}).get('value')
        st = {}
        ScoreRankConverter.convert_rank(1, exam_type, candidate_type, year, ref_year, stats=st,
                                        dep_overrides=dep_overrides,
                                        plan_delta_override=_jc_delta_eff,
                                        province=province)
        dg = st.get('diag') or {}
        k_used = dg.get('k_used')
        degenerate = bool(st.get('no_batch_line')) and bool(st.get('no_plan'))

        def _k_from_components():
            """🔴 UAT-N-FE5：计划侧数据不足以自算时，用「本科＋专科招生计划变化率」生效值合成主键。

            生效值 = 审定值优先（dep_overrides 注入），否则用本次实算分量；
            两项都可用才合成，缺任一或不满足 1+k > 0.2 ⇒ 返回 False，交回原降级处理。
            """
            _b = dep_overrides.get(('k_plan_benke', year))
            _z = dep_overrides.get(('k_plan_zhuanke', year))
            if _b is None:
                _b = dg.get('k_plan_benke')
            if _z is None:
                _z = dg.get('k_plan_zhuanke')
            if _b is None or _z is None:
                return False
            _s = float(_b) + float(_z)
            if (1.0 + _s) <= 0.2:                  # 与 convert_rank 同一异常保护
                return False
            _e = put('k_conversion', round(_s, 6), S_COMPUTED,
                     '本科招生计划变化率 %s ＋ 专科招生计划变化率 %s（审定优先）；'
                     '原始计划数据不足，按分量合成'
                     % (round(float(_b), 6), round(float(_z), 6)))
            _e['k_mode'] = 'components'
            dg['k_mode'] = 'components'
            diag['notes']['k_fallback'] = 'components'
            return True

        if dg and degenerate:
            # 🔴 UAT-N-FE4：计划侧两年数据全缺（本科线位次 + 专科计划）⇒ 本键无值可算。
            #    k_pop 只留 diag 供审计，禁止冒充「本专科招生计划变化率」（Lzy 2026-11-08）。
            # 🔴 UAT-N-FE5：两分量已有生效值（审定优先）时改为合成，不再留空（Lzy 2026-11-08）。
            if not _k_from_components():
                _e = put('k_conversion', None, S_UNAVAILABLE,
                         "ScoreRankConverter.convert_rank：缺 %d 年本科线位次与专科计划，无法计算本专科招生计划变化率"
                         % ref_year)
                _e['k_mode'] = 'pop_only'
                dg['k_mode'] = 'pop_only'
                diag['notes']['k_fallback'] = 'plan_missing'
        elif dg:
            # 🔴 UAT-N-FE4：单项缺失 ⇒ delta 只含一半，属半截值，不得以「系统算出」落库。
            if st.get('no_batch_line') or st.get('no_plan'):
                if not _k_from_components():
                    _e = put('k_conversion', None, S_UNAVAILABLE,
                             "ScoreRankConverter.convert_rank：%s缺失，无法计算完整的本专科招生计划变化率"
                             % ('本科线位次' if st.get('no_batch_line') else '专科计划'))
                    _e['k_mode'] = 'plan_partial'
                    dg['k_mode'] = 'plan_partial'
                    diag['notes']['k_fallback'] = 'plan_partial'
            else:
                put('k_conversion', round(k_used, 6), S_COMPUTED,
                    "ScoreRankConverter.convert_rank(stats['diag'])")
        elif dg:
            put('k_conversion', round(k_used, 6), S_COMPUTED,          # 以下原样，勿改
                "ScoreRankConverter.convert_rank(stats['diag'])")
        elif is_ve:
            put_na('k_conversion')
        else:
            put('k_conversion', None, S_UNAVAILABLE, 'ScoreRankConverter.convert_rank')
        for key in ('k_plan', 'k_plan_benke', 'k_plan_zhuanke', 'k_pop', 'k_suggest', 'k_used', 'k_mode'):
            v = dg.get(key)
            diag[key] = round(v, 6) if isinstance(v, (int, float)) else v
        for _k, _v in st.items():
            if _k != 'diag':
                diag['notes'][_k] = _v
        # ---------- #8b 换算系数分量（UAT-F 方案A：两分量键＋合成主键并存，主键 k_conversion 不动） ----------
        for _pk, _src in (('k_plan_benke', '本科线位次差 ÷ T(参考年)，本科批计划增量的代理口径（文章 +4.5% 对应项）'),
                          ('k_plan_zhuanke', '专科批计划增量 ÷ T(参考年)，精确口径（文章 −3.3% 对应项）')):
            _pv = dg.get(_pk) if dg else None
            if _pv is not None:
                put(_pk, round(_pv, 6), S_COMPUTED,
                    "ScoreRankConverter.convert_rank(stats['diag'])['%s']" % _pk)
            elif is_ve:
                put_na(_pk)
            else:
                put(_pk, None, S_UNAVAILABLE, 'ScoreRankConverter.convert_rank')
        # ---------- #9 公办常规线位次（UAT-M 自动算） ----------
        if not is_gk:
            put_na('pub_regular_rank')
        else:
            _reg_v, _reg_src, _reg_st = cls._pub_regular(exam_type, candidate_type, year, province=province)
            put('pub_regular_rank', _reg_v, _reg_st, _reg_src)

        # ---------- #9b 实际录取最低位次（UAT-M 新键，自动算） ----------
        if not is_gk:
            put_na('pub_actual_low_rank')
        else:
            _act_v, _act_src, _act_st = cls._pub_actual_low(exam_type, candidate_type, year, province=province)
            put('pub_actual_low_rank', _act_v, _act_st, _act_src)

        # ---------- #9c 历史最低参考位次 = 当年常规(生效值) + (上年实际最低 − 上年常规) ----------
        if not is_gk:
            put_na('pub_low_rank')
        else:
            # 🔴 UAT-N：三个入参一律取「生效值」——审定优先，未审定则用本次实算值，
            #    禁读库内陈旧建议值（否则建议值不可复现）。
            _reg_cur = cls._eff_reviewed(exam_type, candidate_type, year, 'pub_regular_rank')
            if _reg_cur is None:
                _reg_cur = params['pub_regular_rank']['value']
            _reg_prev = cls._eff_reviewed(exam_type, candidate_type, year - 1, 'pub_regular_rank')
            if _reg_prev is None:
                _reg_prev = cls._pub_regular(exam_type, candidate_type, year - 1, province=province)[0]
            _act_prev = cls._eff_reviewed(exam_type, candidate_type, year - 1, 'pub_actual_low_rank')
            if _act_prev is None:
                _act_prev = cls._pub_actual_low(exam_type, candidate_type, year - 1, province=province)[0]
            if _reg_cur is None or _reg_prev is None or _act_prev is None:
                put('pub_low_rank', None, S_NEEDS_MARK,
                    '缺当年常规位次或上年(常规/实际最低)位次，无法递推')
            elif _act_prev <= _reg_prev:
                put('pub_low_rank', None, S_NEEDS_MARK,
                    '上年实际最低位次(%s) 不大于上年常规位次(%s)，口径异常' % (_act_prev, _reg_prev))
            else:
                _low = int(round(_reg_cur + (_act_prev - _reg_prev)))
                put('pub_low_rank', _low, S_COMPUTED,
                    '当年常规 %d + (上年实际最低 %d − 上年常规 %d)'
                    % (_reg_cur, _act_prev, _reg_prev))

        # ---------- #10/#11/#12 VE 投档分（仅 VE；非 GS 若库内有值也可算，判据 10） ----------
        ve_base = None
        if is_ve:
            ve_base = (AdmissionData.objects
                       .filter(admission_major__admission_code__exam_type='VE',
                               admission_major__candidate_type=candidate_type,
                               admission_major__admission_code__admission_year=year,
                               admission_major__admission_code__province=province))

        # 🔴 消费侧红线（Lzy 2026-11-07）：平均/最低投档分两行只有录取结束后才有 AdmissionData 可算，
        #    报考当年消费锚点必须取上一年审定值＋等位分换算，禁直取当年行。

        # #10 VE 公办平均投档分（专业级 mean；alt.school_level 院校级先均再均）
        if not is_ve:
            put_na('ve_pub_avg_score')
        else:
            qs_pu = ve_base.filter(admission_major__admission_code__university__school_nature='PU')
            avgs, skipped = cls._collect(qs_pu, 'average_score', positive=True)
            note_skips('ve_pub_avg_score', skipped)
            if avgs:
                sl_mean, _n = cls._school_level_agg(qs_pu, 'average_score', 'mean')
                put('ve_pub_avg_score', round(sum(avgs) / len(avgs), 2), S_COMPUTED,
                    'AdmissionData 聚合（专业级命中 %d 行 / 跳过 %d 行）' % (len(avgs), skipped))
            else:
                _why = ('当年录取未结束，投档数据尚未生成，本行无法推算；报考参考＝上一年审定值＋等位分换算'
                        if year >= datetime.now(timezone.utc).year else
                        '库内无数据（VE %s %d 公办平均分）' % (candidate_type, year))
                put('ve_pub_avg_score', None, S_UNAVAILABLE,
                    'AdmissionData 聚合（命中 0 行 / 跳过 %d 行）' % skipped)

        # #11 VE 公办最低投档分（专业级 min；alt.school_min / alt.p5_trimmed 三口径）
        if not is_ve:
            put_na('ve_pub_low_score')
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
                    'AdmissionData 聚合（命中 %d 行 / 跳过 %d 行）' % (len(lows), skipped))
            else:
                _why = ('当年录取未结束，投档数据尚未生成，本行无法推算；报考参考＝上一年审定值＋等位分换算'
                        if year >= datetime.now(timezone.utc).year else
                        '库内无数据（VE %s %d 公办最低分）' % (candidate_type, year))
                put('ve_pub_low_score', None, S_UNAVAILABLE,
                    'AdmissionData 聚合（命中 0 行 / 跳过 %d 行）' % skipped)

        # #12 VE 民办最低投档分
        if not is_ve:
            put_na('ve_priv_low_score')
        else:
            put_na('ve_priv_low_score')

        # ---------- #13 分层边界（Lzy 2026-11-06 裁定「梯度边界」下线，不再落库） ----------
        put_na('tier_boundary')

        # ---------- #14 考生人数变化项 k_pop（取自 #8 diag，只作建议默认不并入） ----------
        if dg.get('k_pop') is not None:
            put('k_pop', 0.0, S_COMPUTED,
                "UAT-F 补充裁定（Lzy 2026-11-07）：建议值固定 0")
        elif is_ve:
            put_na('k_pop')
        else:
            put('k_pop', None, S_UNAVAILABLE,
                "ScoreRankConverter.convert_rank diag['k_pop']")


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
