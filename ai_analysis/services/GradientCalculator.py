import logging

from django.conf import settings

from core_data.models import AdmissionData, AdmissionMajorCode
from .ScoreRankConverter import ScoreRankConverter

logger = logging.getLogger(__name__)


class GradientParamsError(ValueError):
    """定档参数校验失败（C1-C4）。视图层应转为 400，不得静默回落默认值（BC-3）。"""


class GradientCalculator:
    """
    等效分分差定档内核（M3-8，BC-2/Q7 已冻结业务口径）：
    位次 ->（一分一段表 G-5）-> 等效分 -> 与院校历年录取最低分比 Δ -> 冲/稳/保。
    - 不涉概率：只产档位（冲/稳/保）与分差 Δ，不计算、不返回任何概率值。
    - VE：BC-1 官方无一分一段表 -> method='manual'，陈列近三年数据，不抛错、不定档（CF-1）。
    - 参数优先级：入参 gradient_params > 已保存配置(本期缺省跳过) > settings 默认（BC-3）。
    - 不编造：换算/取数失败一律跳过并计数；无可用数据 gradient=None。
    """

    MODEL_VERSION_GK = 'score-gap-rule-v1'
    MODEL_VERSION_VE = 've-manual-v1'
    GRADIENT_LABELS = {'rush': '冲刺', 'stable': '稳妥', 'safe': '保底'}
    CONFIDENCE_BY_YEARS = {3: 0.90, 2: 0.75, 1: 0.60, 0: 0.30}
    DISPLAY_YEARS = 3

    # ---------- 参数解析与校验（§4.8） ----------

    def _cfg(self):
        return settings.AI_ANALYSIS_CONFIG['gradient']

    @staticmethod
    def _normalize_ranges(raw_ranges):
        """把 {band:{min,max}} 归一为含缺省端的三段；缺省端用 None 表示无限。"""
        out = {}
        for band in ('rush', 'stable', 'safe'):
            d = raw_ranges.get(band) or {}
            out[band] = {'min': d.get('min'), 'max': d.get('max')}
        return out

    def _validate_ranges(self, ranges, limits):
        """C1 单调且完整 + C2 绝对值上限（None 端视为无限，不参与上限校验）"""
        rush, stable, safe = ranges['rush'], ranges['stable'], ranges['safe']
        absmax = limits.get('gap_abs_max', 200)
        for band_name, b in (('rush', rush), ('stable', stable), ('safe', safe)):
            for end in ('min', 'max'):
                v = b[end]
                if v is not None and abs(v) > absmax:
                    raise GradientParamsError(f"C2 违规：{band_name}.{end}={v} 超出分差绝对值上限 {absmax}")
        if stable['min'] is None or stable['max'] is None:
            raise GradientParamsError("C1 违规：stable 区间必须同时具备 min 与 max")
        if not (stable['min'] < stable['max']):
            raise GradientParamsError(f"C1 违规：stable.min({stable['min']}) 必须 < stable.max({stable['max']})")
        if rush['max'] is not None and rush['max'] > stable['min']:
            raise GradientParamsError(f"C1 违规：rush.max({rush['max']}) 不得大于 stable.min({stable['min']})")
        if safe['min'] is not None and stable['max'] > safe['min']:
            raise GradientParamsError(f"C1 违规：stable.max({stable['max']}) 不得大于 safe.min({safe['min']})")
        return ranges

    def resolve_params(self, gradient_params=None):
        """按 入参 > 已保存配置(本期缺省) > settings 默认 解析生效参数（§4.8.1）。"""
        g = self._cfg()
        profiles = g.get('profiles', {})
        limits = g.get('param_limits', {})

        profile_name = g.get('active_profile', 'default')
        if profile_name not in profiles:
            raise GradientParamsError(f"C4 违规：settings active_profile '{profile_name}' 不存在")
        gap_ranges = self._normalize_ranges(profiles[profile_name])
        lookback = g.get('lookback_years', 3)
        aggregate = g.get('gap_aggregate', 'mean')
        param_source = 'settings'
        profile_used = profile_name

        if gradient_params:
            if not isinstance(gradient_params, dict):
                raise GradientParamsError("gradient_params 必须为对象")
            unknown = set(gradient_params) - {'profile', 'gap_ranges', 'lookback_years', 'gap_aggregate'}
            if unknown:
                raise GradientParamsError(f"gradient_params 含未知字段：{sorted(unknown)}")
            param_source = 'request'
            if 'profile' in gradient_params:
                p = gradient_params['profile']
                if p not in profiles:
                    raise GradientParamsError(f"C4 违规：引用的 profile '{p}' 不存在")
                gap_ranges = self._normalize_ranges(profiles[p])
                profile_used = p
            if 'gap_ranges' in gradient_params:
                merged = {k: dict(v) for k, v in gap_ranges.items()}
                for band, d in (gradient_params['gap_ranges'] or {}).items():
                    if band not in merged:
                        raise GradientParamsError(f"C1 违规：未知档位 {band}")
                    merged[band].update(d or {})
                gap_ranges = self._normalize_ranges(merged)
                profile_used = None  # 显式区间覆盖 profile
            if 'lookback_years' in gradient_params:
                lb_cfg = limits.get('lookback_years', {'min': 1, 'max': 6})
                v = gradient_params['lookback_years']
                if not isinstance(v, int) or isinstance(v, bool) or not (lb_cfg['min'] <= v <= lb_cfg['max']):
                    raise GradientParamsError(f"C3 违规：lookback_years={v!r} 不在合法域 [{lb_cfg['min']},{lb_cfg['max']}]")
                lookback = v
            if 'gap_aggregate' in gradient_params:
                allowed = limits.get('gap_aggregate', ['mean', 'latest', 'weighted'])
                if gradient_params['gap_aggregate'] not in allowed:
                    raise GradientParamsError(f"C3 违规：gap_aggregate={gradient_params['gap_aggregate']!r} 不在枚举 {allowed}")
                aggregate = gradient_params['gap_aggregate']

        self._validate_ranges(gap_ranges, limits)
        return {
            'gap_ranges': gap_ranges,
            'lookback_years': lookback,
            'gap_aggregate': aggregate,
            'profile': profile_used,
            'param_source': param_source,
        }

    # ---------- 定档 ----------

    def _band_of(self, gap, ranges):
        rush, stable, safe = ranges['rush'], ranges['stable'], ranges['safe']
        rmax = rush['max'] if rush['max'] is not None else stable['min']
        if gap < rmax:
            return 'rush', rush
        if gap < stable['max']:
            return 'stable', stable
        return 'safe', safe

    def _soft_band_over(self, gap, band_name, band, ranges):
        """band_over 标注：gap 超出该档自身边界（或整体建议软边界）时提示，不改归档。"""
        soft = self._cfg().get('band_soft_bounds', {})
        if band_name == 'rush' and 'rush' in soft and gap < soft['rush']:
            return f'低于建议范围（<{soft["rush"]}），仍归 {self.GRADIENT_LABELS[band_name]}'
        if band_name == 'safe' and 'safe' in soft and gap >= soft['safe']:
            return f'高于建议范围（>={soft["safe"]}），仍归 {self.GRADIENT_LABELS[band_name]}'
        if band.get('min') is not None and gap < band['min']:
            return f'低于该档下界 {band["min"]}，按最近区间归入'
        if band.get('max') is not None and gap >= band['max'] and band_name == 'stable':
            return None
        return None

    # ---------- 数据辅助 ----------

    @staticmethod
    def parse_rank(value):
        if value is None:
            return None
        import re as _re
        cleaned = _re.sub(r'[^\d.]', '', str(value))
        if not cleaned:
            return None
        try:
            num = float(cleaned)
            return int(num) if num.is_integer() else None
        except ValueError:
            return None

    @staticmethod
    def _parse_score(value):
        if value is None:
            return None
        import re as _re
        cleaned = _re.sub(r'[^\d.]', '', str(value))
        if not cleaned or cleaned == '.':
            return None
        try:
            return float(cleaned)
        except ValueError:
            return None

    @staticmethod
    def _to_int(value):
        """M4-GAP-1：年份等标量的安全取整（''/None/非数字 ⇒ None，不抛错）。"""
        try:
            return int(str(value).strip()) if str(value).strip() else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def gap_mode_flag():
        """M4-GAP-1 §6：口径开关**单点**读取（'eq' 默认 / 'raw' 回退）。

        非法值 ⇒ 按默认 'eq' 处理并告警（宁可口径正确，也不静默走回退态）。
        """
        mode = (settings.AI_ANALYSIS_CONFIG or {}).get('gap_mode', 'eq')
        if mode not in ('eq', 'raw'):
            logger.warning("gap_mode 取值非法，按默认 'eq' 处理", extra={'gap_mode': mode})
            return 'eq'
        return mode

    def _eq_for_year(self, student_rank, exam_type, ct, t, student_score, gap_mode,
                     from_year=None, manual_eq=None, province='FJ'):
        """🔴 M4-GAP-1 §6：档位侧「取等位分的那一行」只在这里。

        'eq'  ⇒ 位次经目标年一分一段表换算成等效分（表缺失/位次超表尾 ⇒ None，交调用方按既有
                「跳过该年＋置信度打折」处理，🔴 不在内核引入逐条裸分降级——那会改写 M3-8 的
                不编造纪律，词 §2 的逐条降级只适用于窗口层，分歧已在报告 §登记 留痕）；
        'raw' ⇒ 直接返回考生原始分（＝本笔之前的数值，回退开关）。
        排序/聚合/定档不感知本开关。
        M4-3-OC-8：`from_year`＝考生报考年；与 `t` 相邻时先换算位次再查 t 年表，
        跨年／VE／无表 ⇒ convert_rank 返回 None ⇒ 沿用 k=1 旧行为（只留痕不抛错）。
        """
        # 🔴 M4-3-OC-4：VE-GS 的等位分由顾问录入，**同一值用于全部参照年**——
        #   它是「已换算到参考年尺度」的单点值，本身不再逐年换算（VE 无一分一段表）。
        #   本分支必须在 gap_mode=='raw' 之前：VE 的 score 是技能测试分，raw 口径对它无意义。
        if manual_eq is not None:
            return manual_eq
        if gap_mode == 'raw':
            return student_score
        # M4-3-OC-9d：审定换算系数存在 ⇒ 传 k_override；否则 None ⇒ 完全退回自算 k_plan
        k = ScoreRankConverter.resolve_k(exam_type, ct, from_year)
        return ScoreRankConverter.rank_to_score(student_rank, exam_type, ct, t,
                                                from_year=from_year, k_override=k, province=province)

    def _identity_years(self, am, year, lookback):
        """G-4：同大学×同专业目录×同类别×同考试类型、早于目标年的最近 lookback 个不同年份（不限 direction）。"""
        rows = (AdmissionMajorCode.objects
                .filter(admission_code__university_id=am.admission_code.university_id,
                        major_id=am.major_id,
                        candidate_type=am.candidate_type,
                        admission_code__exam_type=am.admission_code.exam_type,
                        admission_code__admission_year__lt=year)
                .values_list('admission_code__admission_year', flat=True).distinct())
        return sorted(rows, reverse=True)[:lookback]

    def _year_lowest_ref(self, am, t):
        """该年"校×专业目录×类别"录取最低分；多行取最小；失败 None。"""
        rows = AdmissionData.objects.filter(
            admission_major__admission_code__university_id=am.admission_code.university_id,
            admission_major__major_id=am.major_id,
            admission_major__candidate_type=am.candidate_type,
            admission_major__admission_code__admission_year=t,
        ).values_list('lowest_score', flat=True)
        vals = [self._parse_score(v) for v in rows]
        vals = [v for v in vals if v is not None]
        return min(vals) if vals else None

    def _display_data(self, am, year):
        """近 DISPLAY_YEARS 年（含当年，若有）陈列数据，只读不算（VE / 数据不足共用）。"""
        rows = (AdmissionData.objects
                .filter(admission_major__admission_code__university_id=am.admission_code.university_id,
                        admission_major__major_id=am.major_id,
                        admission_major__candidate_type=am.candidate_type,
                        admission_major__admission_code__exam_type=am.admission_code.exam_type,
                        admission_major__admission_code__admission_year__lte=year)
                .select_related('admission_major__admission_code', 'admission_major__major')
                .order_by('-admission_major__admission_code__admission_year')[:40])
        by_year, out = set(), []
        for r in rows:
            y = r.admission_major.admission_code.admission_year
            if len({*by_year, y}) > self.DISPLAY_YEARS and y not in by_year:
                break
            by_year.add(y)
            m = r.admission_major.major
            out.append({
                'admission_year': y,
                'major_name': m.major_name if m else None,
                'major_direction': r.admission_major.major_direction or None,
                'planned_enrollment': (r.planned_enrollment or '').strip() or None,
                'highest_score': (r.highest_score or '').strip() or None,
                'average_score': (r.average_score or '').strip() or None,
                'lowest_score': (r.lowest_score or '').strip() or None,
                'admission_rank': None if am.admission_code.exam_type == 'VE' else ((r.admission_rank or '').strip() or None),
            })
            if len(by_year) >= self.DISPLAY_YEARS:
                break
        return sorted(out, key=lambda x: -x['admission_year'])

    def _scenario(self, am, year):
        return 1 if AdmissionData.objects.filter(
            admission_major=am,
            admission_major__admission_code__admission_year=year).exists() else 2

    def _confidence(self, n_used, skipped, similar):
        # 基础按可用年数映射；有跳过年或走同类参照各乘 0.8，下限 0.30（§4.4.9）
        c = self.CONFIDENCE_BY_YEARS.get(min(n_used, 3), 0.30)
        if skipped:
            c *= 0.8
        if similar:
            c *= 0.8
        return round(max(0.30, min(1.0, c)), 4)

    # ---------- 主入口 ----------

    def calculate(self, student=None, admission_major=None, year=None,
                  score=None, rank=None, gradient_params=None):
        am = admission_major
        if am is None:
            raise ValueError("缺少招生专业（admission_major）")
        code = am.admission_code
        exam_type = code.exam_type or 'GK'
        ct = am.candidate_type
        if year is None:
            # M4-GAP-1 §3.2：year 语义统一＝「考生报考年」。优先取考生档案；取不到才回落候选录取年
            # 并🔴 告警——静默回落＝位次起点错一年＋等位分退化为裸分差＋跳过最新一年录取线（词 §1.2）。
            # 🔴 不新增 student_year 之类的并列参数、不拆双年份（词 §1.3）。
            student_year = self._to_int(getattr(student, 'admission_year', None))
            if student_year is not None:
                year = student_year
            else:
                year = code.admission_year
                logger.warning("缺少报考年份，回落候选年 %s，等位分可能退化", year, extra={
                    'student_id': getattr(student, 'id', None),
                    'admission_major_id': getattr(am, 'id', None),
                    'fallback_year': year})
        year = int(year)
        scenario = self._scenario(am, year)

        # ---- VE 分支（BC-1/CF-1 ← M4-3-OC-4）----
        #   🔴 Lzy 2026-10-24 裁决：VE **只做 GS 类**自动定档；其余 30 类永久人工定档。
        #   GS 已录入 manual_eq_score ⇒ 走单年口径自动定档；
        #   GS 未录入 ⇒ 维持 CF-1 兜底（返回体逐字不变，见 test_ve_manual_no_raise）。
        ve_manual_eq = None
        if exam_type != 'GK':
            if (ct or '') != 'GS':
                return {
                    'gradient': None, 'gradient_label': None,
                    'confidence': 0.0, 'scenario': scenario,
                    'model_version': self.MODEL_VERSION_VE, 'hist_years_used': 0, 'rank_anchors': None,
                    'method': 'manual', 'grading': 'manual',
                    'reason': 'VE 仅 GS 类做自动定档（2026-10-24 裁决）：其他类别由顾问人工定档',
                    'display_data': self._display_data(am, year),
                    'note': '按 CF-1：非官方位次数据系统内不参与计算与定档；请咨询师人工定档',
                }
            ve_manual_eq = self._parse_score(getattr(student, 'manual_eq_score', None))
            if ve_manual_eq is None:
                return {
                    'gradient': None, 'gradient_label': None,
                    'confidence': 0.0, 'scenario': scenario,
                    'model_version': self.MODEL_VERSION_VE, 'hist_years_used': 0, 'rank_anchors': None,
                    'method': 'manual', 'grading': 'manual',
                    'reason': 'VE 无官方一分一段表（BC-1）：未录入等位分，档位须咨询师人工判定',
                    'display_data': self._display_data(am, year),
                    'note': '按 CF-1：非官方位次数据系统内不参与计算与定档；请咨询师人工定档',
                }

        # ---- GK：解析生效参数（第3步先于取数，非法入参立即报错，不静默降级） ----
        params = self.resolve_params(gradient_params)
        gap_ranges = params['gap_ranges']
        gap_mode = self.gap_mode_flag()          # M4-GAP-1 §6：口径开关（单点）

        # ---- 第2步：考生位次 ----
        student_rank = self.parse_rank(rank if rank is not None else (getattr(student, 'rank', None) if student else None))
        if ve_manual_eq is not None:
            # 🔴 M4-3-OC-4：VE 的 score/rank 是技能测试口径，**一律不用**；
            #    等位分唯一来源＝录入值，且不做任何位次换算（VE 无一目一段表）。
            student_rank = None
            student_score = ve_manual_eq
        else:
            if student_rank is None and score is None and student is not None:
                score = getattr(student, 'score', None)
            student_score = self._parse_score(score)
        converted = False
        if student_rank is None and student_score is not None and ve_manual_eq is None:
            student_rank = ScoreRankConverter.score_to_rank(int(student_score), exam_type, ct, year,
                                                            province=getattr(student, 'exam_province', None) or 'FJ')
            converted = student_rank is not None
        if student_rank is None and ve_manual_eq is None:
            return {
                'gradient': None, 'gradient_label': None,
                'confidence': 0.0, 'scenario': scenario,
                'model_version': self.MODEL_VERSION_GK, 'hist_years_used': 0, 'rank_anchors': None,
                'method': 'score_gap',
                'score_gap': {'status': 'insufficient_input',
                              'param_source': params['param_source'],
                              'gap_ranges_used': gap_ranges,
                              'lookback_years_used': params['lookback_years'],
                              # M4-GAP-1 §3.5：只增不改（旧消费方不受影响）
                              'gap_mode': 'raw_fallback', 'grading_year': year},
                'display_data': self._display_data(am, year),
                'basis': ['GK 考生缺少位次与可换算分数，不产档位（不编造）'],
                'note': '数据不足：无有效位次，且分数经一分一段表不可换算（目标年无表或超出表尾），不产档位',
            }

        # ---- 第4-5步：逐年 gap ----
        # 🔴 M4-3-OC-4 §4：VE 恒 hist_years_used=1（只有单年可比，无跨年可比性）。
        lookback = 1 if ve_manual_eq is not None else params['lookback_years']
        hist_years = self._identity_years(am, year, lookback)
        eq_scores, ref_scores, gaps, skipped_years = {}, {}, {}, []
        for t in hist_years:
            # M4-GAP-1：换算走单点（'raw' ⇒ 原始分＝改动前数值；'eq' ⇒ 位次经 t 年表换算）
            eq = self._eq_for_year(student_rank, exam_type, ct, t, student_score, gap_mode,
                                   from_year=year, manual_eq=ve_manual_eq,
                                   province=getattr(student, 'exam_province', None) or 'FJ')
            ref = self._year_lowest_ref(am, t)
            if eq is None or ref is None:
                skipped_years.append(t)
                continue
            eq_scores[t] = eq
            ref_scores[t] = ref
            gaps[t] = round(eq - ref, 2)

        reference = 'direct'
        similar_used = False
        # ---- 第8步：无历史兜底 D-2（同地区同类院校参照） ----
        # 🔴 M4-3-OC-4 §4：VE 无参照系（同类院校的"最低分均值"在 VE 尺度上无可比性），必须短路。
        if not gaps and ve_manual_eq is None and self._cfg().get('similar_reference', {}).get('enabled', True):
            sim_years = sorted({y for y in (year - 1, year - 2, year - 3)}, reverse=True)
            uni = code.university
            cat = am.major.major_category if am.major else None
            if cat:
                for t in sim_years:
                    vals = AdmissionData.objects.filter(
                        admission_major__admission_code__university__region=uni.region,
                    ).exclude(
                        admission_major__admission_code__university_id=code.university_id  # D-2：仅限"其他院校"
                    ).filter(
                        admission_major__major__major_category=cat,
                        admission_major__candidate_type=ct,
                        admission_major__admission_code__exam_type=exam_type,
                        admission_major__admission_code__admission_year=t,
                    ).values_list('lowest_score', flat=True)
                    parsed = [self._parse_score(v) for v in vals]
                    parsed = [v for v in parsed if v is not None]
                    eq = self._eq_for_year(student_rank, exam_type, ct, t, student_score, gap_mode,
                                           from_year=year, manual_eq=ve_manual_eq,
                                           province=getattr(student, 'exam_province', None) or 'FJ')
                    if not parsed or eq is None:
                        skipped_years.append(t)
                        continue
                    ref = sum(parsed) / len(parsed)
                    eq_scores[t] = eq
                    ref_scores[t] = round(ref, 2)
                    gaps[t] = round(eq - ref, 2)
                if gaps:
                    reference = 'similar'
                    similar_used = True

        n_used = len(gaps)
        hist_years_used = n_used
        if not gaps:
            return {
                'gradient': None, 'gradient_label': None,
                'confidence': round(self.CONFIDENCE_BY_YEARS[0] * (0.8 ** len(skipped_years)), 4),
                'scenario': scenario,
                'model_version': self.MODEL_VERSION_GK, 'hist_years_used': hist_years_used, 'rank_anchors': None,
                'method': 'score_gap',
                'score_gap': {'status': 'no_history',
                              'student_rank': student_rank,
                              'skipped_years': skipped_years,
                              'param_source': params['param_source'],
                              'gap_ranges_used': gap_ranges,
                              'lookback_years_used': params['lookback_years'],
                              'n_used': 0, 'reference': reference,
                              # M4-GAP-1 §3.5：无可用参照年 ⇒ 本候选未用上等位分（只增不改）
                              'gap_mode': 'raw_fallback', 'grading_year': year},
                'display_data': self._display_data(am, year),
                'basis': ['无可用历史年份（等效分或院校最低分缺失），不产档位（不编造）'],
                'note': '历史数据不足：建议人工复核或稍后再试',
            }

        # ---- 第6步：聚合代表 Δ ----
        ordered = sorted(gaps.keys(), reverse=True)  # 新->旧
        vals = [gaps[t] for t in ordered]
        agg = params['gap_aggregate']
        if agg == 'latest':
            gap_rep = vals[0]
        elif agg == 'weighted':
            weights = list(range(len(vals), 0, -1))
            gap_rep = sum(v * w for v, w in zip(vals, weights)) / sum(weights)
        else:
            gap_rep = sum(vals) / len(vals)
        gap_rep = round(gap_rep, 2)

        # ---- 第7步：定档 ----
        band_name, band = self._band_of(gap_rep, gap_ranges)
        band_over = self._soft_band_over(gap_rep, band_name, band, gap_ranges)

        confidence = self._confidence(n_used, skipped_years, similar_used)
        basis = [
            # M4-GAP-1 §3.2：位次来源必须写明年表，否则审计看字段名会误以为已按等位分处理
            (f'考生位次 {student_rank}（{year}年表换算，G-5）' if converted else
             f'考生位次 {student_rank}（档案位次；等效分按 {year}年表换算，G-5）'),
            f'等效分：' + '；'.join(f'{y}年 {eq_scores[y]}分' for y in ordered),
            f'院校该专业历年最低分：' + '；'.join(f'{y}年 {ref_scores[y]}分' for y in ordered),
            f'分差Δ（等效分-院校线）：' + '；'.join(f'{y}年 {gaps[y]:+}' for y in ordered),
            f'代表Δ({agg})={gap_rep:+} → {self.GRADIENT_LABELS[band_name]}（区间来源：{params["param_source"]}）',
        ]
        if similar_used:
            basis.append('无该专业直接历史，采用同地区同类院校参照（D-2）')

        return {
            'gradient': band_name,
            'gradient_label': self.GRADIENT_LABELS[band_name],
            'confidence': confidence,
            'scenario': scenario,
            'model_version': self.MODEL_VERSION_GK,
            'hist_years_used': hist_years_used,
            'rank_anchors': None,
            'method': 'score_gap',
            # 🔴 v1.1 修正 §3.5 表达式：v1 写 `'manual' if ve_manual_eq is None else 'auto'`，
            #    但本返回体是 **GK 与「VE-GS 已录入」共用**的，而 `ve_manual_eq` 在 GK 路径上
            #    恒为 None ⇒ GK 会被错标成 'manual'（GK 是经一分一段表的**自动**定档）。
            #    能走到本返回体的只有两种：GK（自动）、VE-GS 已录入（自动）
            #    ⇒ 一律 'auto'。VE 未录入 / 非 GS 已在 §3.1 提前 return，到不了这里。
            'grading': 'auto',
            'single_year': ve_manual_eq is not None,
            'manual_eq_score': ve_manual_eq,
            'score_gap': {
                'student_rank': student_rank,
                'student_eq_scores': eq_scores,
                'uni_ref_scores': ref_scores,
                'gaps': gaps,
                'gap_rep': gap_rep,
                'aggregate': agg,
                'profile': params['profile'],
                'param_source': params['param_source'],
                'gap_ranges_used': gap_ranges,
                'lookback_years_used': params['lookback_years'],
                'n_used': n_used,
                'skipped_years': skipped_years,
                'band': band,
                'band_over': band_over,
                'reference': reference,
                # M4-GAP-1 §3.5：口径与换算年留痕（只增不改）
                'gap_mode': gap_mode, 'grading_year': year,
                # 🔴 M4-3-OC-4：VE-GS 单点录入值留痕（GK 恒 None）
                'manual_eq_score': ve_manual_eq,
            },
            'basis': basis,
        }
