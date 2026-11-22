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
    def _load_group(cls, exam_type: str, candidate_type: str, year: int, province: str = 'FJ'):
        key = (province, exam_type, candidate_type, year)
        if key in cls._cache:
            return cls._cache[key]
        with cls._lock:
            if key in cls._cache:
                return cls._cache[key]
            rows = list(
                ScoreRankTable.objects.filter(
                    province=province,
                    exam_type=exam_type, candidate_type=candidate_type, admission_year=year
                ).order_by('score').values_list('score', 'cumulative')
            )
            if not rows:
                data = None
                logger.debug("一分一段表无该组数据，返回 None",
                             extra={'province': province, 'exam_type': exam_type, 'candidate_type': candidate_type, 'year': year})
            else:
                asc = sorted(rows, key=lambda r: r[0])            # 分数升序
                data = {'asc': asc,
                        'desc': sorted(asc, key=lambda r: -r[0]),  # 分数降序
                        # 官方口径 cumulative 自高分向低分递增 -> 最大累计在最低分端
                        'max_cum': asc[0][1]}
            cls._cache[key] = data
            return data

    @classmethod
    def has_table(cls, exam_type: str, candidate_type: str, year: int, province: str = 'FJ') -> bool:
        return cls._load_group(exam_type, candidate_type, year, province=province) is not None

    @classmethod
    def score_to_rank(cls, score: int, exam_type: str, candidate_type: str, year: int,
                      province: str = 'FJ'):
        """
        分数 -> 代表性位次（= 该分数段 cumulative，即该分的最低位次 / 位次上限）。
        低于表内最低分 -> 表内最大累计人数（兜底为"全省尾部"，仍为官方口径数值，非编造）。
        表不存在 -> None。
        """
        data = cls._load_group(exam_type, candidate_type, year, province=province)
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

    # ---------- M4-3-OC-8：相邻年位次换算 ----------
    # 🔴 为什么存在（词 §1.1）：现状＝「换算系数恒为 1」——拿考生报考年的绝对位次直接查往年表，
    #    隐含「同一绝对位次在不同年代表同一相对位置」，实测不成立（C01 偏 +23 分）。
    # 🔴 只修「相邻年」（词 §1.1 Lzy 裁决：不做跨两年以上换算，其余年份仅作参考）。
    _plan_cache = {}

    @classmethod
    def _jc_plan_total(cls, exam_type: str, candidate_type: str, year: int, province: str = 'FJ'):
        """该年专科批计划总数。取不到 ⇒ None。

        🔴 口径（BE-W21-45/BE-W21-46）：按招生省份与批次圈定；专科批（ZK）单值汇总，
           专科提前批不并入专科批计划；仅在该年该类别没有任何专科批行时，退回
           「排除本科批与专科提前批」口径（历史脏数据兜底，正常路径恒命中专科批）。
           实测基准：2025 LS 17213 / WL 61713。
        BE-W22-02：批次条件改取 ``AdmissionMajorCode.batch``（AC 已改多值存储，不再作单值判据）。
        """
        key = ('jc2', province, exam_type, candidate_type, year)      # 口径版本位（含招生省份）
        if key in cls._plan_cache:
            return cls._plan_cache[key]
        from core_data.models import AdmissionData
        base = (AdmissionData.objects
                .filter(admission_major__admission_code__exam_type=exam_type,
                        admission_major__candidate_type=candidate_type,
                        admission_major__admission_code__admission_year=year,
                        admission_major__admission_code__province=province))
        qs = base.filter(admission_major__batch='ZK')
        if not qs.exists():
            qs = base.exclude(admission_major__batch__in=('BK', 'ZT'))
            logger.debug("该年专科批计划未标注批次，退回排除本科批与专科提前批口径",
                         extra={'exam_type': exam_type, 'candidate_type': candidate_type, 'year': year})
        vals = qs.values_list('planned_enrollment', flat=True)
        total, hit = 0, 0
        for v in vals:
            try:
                total += float(str(v).replace(',', '').strip())
                hit += 1
            except (TypeError, ValueError):
                continue
        out = total if hit else None
        cls._plan_cache[key] = out
        return out

    @classmethod
    def _batch_line_rank(cls, exam_type: str, candidate_type: str, year: int, province: str = 'FJ'):
        """本科线位次 = 该年「本科批控制线」标记行在一分一段表中的 cumulative。

        🔴 本科线分数【不落 settings、不落常量】（词 v2 修订）：它由省考试院公布，导入/标记时写在
           ScoreRankTable.batch_line 字段上（值 'BK'），与该年一分一段表同源同表。
        未标记 ⇒ None（调用方降级为「仅专科计划增量」并记 stats['no_batch_line']）。
        """
        from core_data.models import ScoreRankTable as _SRT
        key = ('bl', province, exam_type, candidate_type, year)
        if key in cls._plan_cache:
            return cls._plan_cache[key]
        row = (_SRT.objects
               .filter(province=province, exam_type=exam_type, candidate_type=candidate_type,
                       admission_year=year, batch_line='BK')
               .values_list('score', 'cumulative')
               .first())
        out = row[1] if row else None
        if row is None:
            logger.debug("该年未标记本科线，换算降级为仅专科计划增量",
                         extra={'province': province, 'exam_type': exam_type, 'candidate_type': candidate_type, 'year': year})
        cls._plan_cache[key] = out
        return out

    @classmethod
    def convert_rank(cls, rank, exam_type, candidate_type, from_year, to_year,
                     stats=None, k_override=None, dep_overrides=None,
                     plan_delta_override=None, province: str = 'FJ'):
        """相邻年位次换算（M4-3-OC-8）。

        from_year（报考年）位次 → to_year（参考年）参考位次。
        🔴 只在 |from_year − to_year| == 1 时换算；相同年原样返回；**跨两年以上一律返回 None**
           （Lzy 2026-10-24：不做跨两年以上换算，其余年份仅作参考）。
        返回 None ⇒ 调用方沿用旧行为（k=1），但必须在 stats 里留痕。

        k_override：🔴 顾问审定后的换算系数（`M4-3-OC-9` 落库值）。
          - None（默认，本期行为）⇒ k = k_plan（纯计划增量口径）。
          - 非 None ⇒ k = k_override，对应考生人数变化等人工判断项已由顾问审定并入。
          ⚠️ `k_override` 只允许来自审定记录（带 `reviewed_by/at/note`）；
             🔴 禁止在代码或 settings 里写死「年份 → 系数」对照表（词 §5-5）。

        dep_overrides：UAT-I 依赖审定值注入（联动重算）。形如 {('total_candidates', 2025): 66356, ...}；
          键为 (param_key, admission_year)，值必须来自 ExamYearParam.reviewed_value。
          None（默认）⇒ 行为与本函数历史版本完全一致（取值直读源表）。

        plan_delta_override：🔴 UAT-N-FE6「专科批招生计划增量」生效值（审定优先）。
          非 None ⇒ 专科项直接用该增量（delta_override / T），不再用两年 total 相减；
          None（默认）⇒ 本函数历史行为（total 相减），数值与改前逐位相同。

        公式（词 §1.3，文章原法「今年 = 去年 × (1+k)」；本项目方向是【把考生搬到往年】⇒ 除以 (1+k)）：
            Δ      = Δ本科批（本科线位次差） + Δ专科批总计划
            k_plan = Δ / T(to_year)          T = 该年一分一段表总人数（max_cum）
            往年位次 = 报考年位次 / (1 + k_used)
        """
        if rank is None or from_year is None or to_year is None:
            return None
        from_year, to_year = int(from_year), int(to_year)
        if from_year == to_year:
            return rank
        if abs(from_year - to_year) != 1:
            cls._note(stats, 'skipped_multi_year')
            return None
        if exam_type != 'GK':
            cls._note(stats, 'skipped_non_gk')     # VE 无一分一段表，走人工录入（OC-4）
            return None
        # UAT-I：依赖审定值优先，回退源表（依赖键: total_candidates/benke_line_rank/jc_plan_total）
        _dep = dep_overrides or {}

        def _rv(key, y, fallback):
            v = _dep.get((key, int(y)))
            return fallback if v is None else v

        t_to = _rv('total_candidates', to_year, cls._total(exam_type, candidate_type, to_year, province=province))
        if not t_to:
            cls._note(stats, 'no_table')           # 判据 8：无表 ⇒ None，绝不插值
            return None

        delta = 0.0
        # ① 本科批扩招量 = 本科线位次(from) − 本科线位次(to)
        r_from = _rv('benke_line_rank', from_year, cls._batch_line_rank(exam_type, candidate_type, from_year, province=province))
        r_to = _rv('benke_line_rank', to_year, cls._batch_line_rank(exam_type, candidate_type, to_year, province=province))
        if r_from is not None and r_to is not None:
            delta += (r_from - r_to)
        else:
            cls._note(stats, 'no_batch_line')      # 降级为「仅专科计划增量」
        # ② 专科批计划增量（UAT-N-FE6：审定「专科批招生计划增量」优先，否则两年 total 相减）
        if plan_delta_override is not None:
            d_zhuanke = float(plan_delta_override)
            delta += d_zhuanke
        else:
            p_from = _rv('jc_plan_total', from_year,
                         cls._jc_plan_total(exam_type, candidate_type, from_year, province=province))
            p_to = _rv('jc_plan_total', to_year,
                       cls._jc_plan_total(exam_type, candidate_type, to_year, province=province))
            if p_from is not None and p_to is not None:
                d_zhuanke = p_from - p_to
                delta += d_zhuanke
            else:
                d_zhuanke = None
                cls._note(stats, 'no_plan')

        k_plan = delta / float(t_to)
        k_benke = ((r_from - r_to) / float(t_to)) if (r_from is not None and r_to is not None) else None
        k_zhuanke = (d_zhuanke / float(t_to)) if d_zhuanke is not None else None
        # ②b 考生人数变化项：只算出来给顾问审定当依据，🔴 默认不并入 k（词 §5-5）
        t_from = _rv('total_candidates', from_year, cls._total(exam_type, candidate_type, from_year, province=province))
        k_pop = ((t_from - t_to) / float(t_to)) if t_from else None

        k = k_override if k_override is not None else k_plan
        if (1.0 + k) <= 0.2:                       # 异常保护：不得出现负/近零分母
            cls._note(stats, 'k_out_of_range')
            return None
        if isinstance(stats, dict):
            dg = stats.setdefault('diag', {})
            dg['k_plan'] = round(k_plan, 6)
            dg['k_plan_benke'] = (round(k_benke, 6) if k_benke is not None else None)
            dg['k_plan_zhuanke'] = (round(k_zhuanke, 6) if k_zhuanke is not None else None)
            dg['k_pop'] = (round(k_pop, 6) if k_pop is not None else None)
            dg['k_suggest'] = (round(k_plan + k_pop, 6) if k_pop is not None else None)
            dg['k_used'] = round(k, 6)
            dg['k_mode'] = ('override' if k_override is not None else 'plan_only')
        cls._note(stats, 'converted')
        return int(round(rank / (1.0 + k)))

    @classmethod
    def _total(cls, exam_type, candidate_type, year, province: str = 'FJ'):
        data = cls._load_group(exam_type, candidate_type, year, province=province)
        return data['max_cum'] if data else None

    @staticmethod
    def _note(stats, key):
        if isinstance(stats, dict):
            stats[key] = stats.get(key, 0) + 1

    @classmethod
    def rank_to_score(cls, rank: int, exam_type: str, candidate_type: str, year: int,
                      from_year=None, stats=None, k_override=None, province: str = 'FJ'):
        """
        位次 -> 分数：官方一分一段的 cumulative 随分数降低而增大，
        故取【满足 cumulative >= rank 的最高 score】＝该位次所在的分数段（向下取整到分段线）。
        注：PM 提示词原文写"最小 score"，与官方累计方向不符，按数据事实修正（已在回填记录留痕）。
        rank 大于表内最大累计（尾部之外）-> None（不编造）。

        M4-3-OC-8：`from_year`（报考年）非空时先做相邻年位次换算再查 `year` 年的表；
        换算不成立（跨年/VE/无表/异常）⇒ 沿用旧行为（k=1）直接查表，只留痕不抛错。

        M4-3-OC-9d：`k_override` 由调用方经 `resolve_k` 取得并显式传入（审定换算系数），
        **本方法不自动读库**；None（默认）⇒ convert_rank 走自算 k_plan（降级路径，数值零变化）。
        """
        if from_year is not None:
            converted = cls.convert_rank(rank, exam_type, candidate_type, from_year, year, stats,
                                         k_override=k_override, province=province)
            if converted is not None:
                rank = converted
        data = cls._load_group(exam_type, candidate_type, year, province=province)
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
    def resolve_k(cls, exam_type, candidate_type, from_year):
        """从审定记录取换算系数 k。🔴 只认 status='reviewed'，绝不用 suggested_value。

        返回 float 或 None（None ⇒ 调用方不传 k_override ⇒ convert_rank 走自算 k_plan）。
        🔴 不缓存：审定为 override 后必须立刻生效，类级缓存会造成「审了不生效」。
        """
        # 延迟 import：见 M4-3-OC-9d 词 §1.5，禁止提到模块顶层（防与 PlanExportService 互引成硬环）
        from workflow.models import ExamYearParam
        if from_year is None:
            return None
        try:
            year = int(from_year)
        except (TypeError, ValueError):
            return None
        row = (ExamYearParam.objects
               .filter(exam_type=exam_type, candidate_type=candidate_type,
                       admission_year=year, param_key='k_conversion',
                       status=ExamYearParam.STATUS_REVIEWED)
               .values_list('reviewed_value', flat=True)
               .first())
        if row is None:          # 无行 或 reviewed_value 为 NULL
            return None
        try:
            return float(row)
        except (TypeError, ValueError):   # 审定值塞了脏数据 ⇒ 降级自算，不抛错
            return None

    @classmethod
    def clear_cache(cls):
        cls._cache.clear()
        cls._plan_cache.clear()      # 🔴 M4-3-OC-8：不清则测试/进程内会串用上一轮的专科计划总数与本科线位次