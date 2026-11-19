"""{Y} 参考位次 / 参考最低分 的唯一实现 ＋ 跨年取数（B 方案 BE-1）。

原实现位于 core_data/views/rankapi.py 的 `_calc_ref_rank` / `_calc_ref_score`，
AI 方案生成侧（PlanGenerator / agent / 迁移命令）需要同一套口径，故上移为公共函数，
rankapi 改为 import 调用。🔴 禁止再复制第二份。
"""
from core_data.models import AdmissionData, AdmissionMajorCode
from django.db.models import Max, Q


def calc_ref_rank(prev_rank, exam_type, candidate_type, data_year, mode='rank', stats=None):
    """{Y}参考位次 = round(前一年投档位次 × (1 + k))。

    🔴 k 与任何位次无关：`(1 + k)` 是该年该类别唯一的年际系数，由
       `k = [Δ本科批(本科线位次差) + Δ专科批计划] / T(参考年)` 求出，全部是年级别的量。
       原式 `prev_rank × 考生位次 / convert_rank(考生位次)` 中考生位次被完全约掉，
       故本函数**不需要考生位次**；调一次 convert_rank 只为取 k（占位传 1）。
    🔴 只调【正向】convert_rank（Y→Y-1）。反向调 convert_rank(前一年位次, Y-1→Y)
       会让 k 的分母从 T(Y-1) 变成 T(Y)，本例差约 0.5%，结果是「参考位次说能冲、档位却是保」
       的自相矛盾。
    VE 无一分一段表（convert_rank 内部直接返回 None）⇒ 一律 None。

    Args:
        prev_rank: 前一年投档位次（int 或 None；调用方负责从 CharField 解析）
        stats: 可选 dict。传入时回填 `stats['k_used']`（本次换算实算的 k，6 位小数；
               算不出时写 None）与 `stats['diag']`（convert_rank 的诊断项）。
               🔴 仅写出参，不参与任何判定，不改变返回值。
    """
    if prev_rank is None or data_year is None or mode != 'rank':
        return None
    if exam_type != 'GK':
        return None
    diag = {}
    try:
        from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
        # 占位 1：k 与位次无关，此处只为触发 diag 回填，返回值不使用
        ScoreRankConverter.convert_rank(
            1, exam_type, candidate_type, data_year, data_year - 1, stats=diag)
    except Exception:
        return None
    k_used = (diag.get('diag') or {}).get('k_used')
    if isinstance(stats, dict):
        stats['k_used'] = k_used
        stats['diag'] = diag
    if k_used is None:
        return None
    return int(round(float(prev_rank) * (1.0 + float(k_used))))


def calc_ref_score(ref_rank, exam_type, candidate_type, data_year, province='FJ'):
    """{Y} 参考最低分 = 把「{Y} 参考位次」按 {Y}（报考当年）一分一段表反查分数。

    🔴 只查表、不换算：ref_rank 已是折算后的等效位次，**禁止传 from_year**（会二次换算）。
    VE 无一分一段表、ref_rank 为空、当年无分段表 ⇒ 返回 None（不编造）。
    🔴 越表尾（Lzy 2026-11-15 裁定）：折算后的位次超出当年一分一段表最大累计时，
      查表必然失败；此时**取当年专科批省控线分数**作为参考分，不再返回 None。
      省控线与一分一段表同源同表（`ScoreRankTable` 的 `batch_line` 标记为 `zhuanke`），不引入第二数据源；
      未标记专科线 ⇒ 仍返回 None（不编造）。
    """
    if ref_rank is None or exam_type != 'GK' or data_year is None:
        return None
    try:
        from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
        val = ScoreRankConverter.rank_to_score(
            int(ref_rank), exam_type, candidate_type, data_year, province=province)
    except Exception:
        return None
    if val is not None:
        return int(val)
    try:
        from core_data.models import ScoreRankTable
        line = (ScoreRankTable.objects
                .filter(province=province, exam_type=exam_type, candidate_type=candidate_type,
                        admission_year=data_year, batch_line='zhuanke')
                .values_list('score', flat=True)
                .first())
    except Exception:
        return None
    return int(line) if line is not None else None


# ---------------------------------------------------------------- 跨年取数

COMBO_FIELDS = ('university_id', 'major_id', 'candidate_type',
                'major_direction', 'target_region')


def row_combo(am):
    """招生专业行的跨年匹配键 `(university_id, major_id, candidate_type,
    major_direction, target_region)`。

    🔴 `project_code`（招生代码）**按年重编**：8329 在 2023=三亚航空、2024=眉山药科、
       2025=南京铁道。拿它跨年匹配会**静默错配到另一所学校**，既不为空也不报错。
    🔴 禁用 `(project_code, major_code)` 作跨年键。同一学校同一专业的跨年锚点只有本函数。

    `am` 必须是 AdmissionMajorCode 实例（需 `select_related('admission_code')`）。
    """
    if am is None:
        return None
    ac = getattr(am, 'admission_code', None)
    return (
        int(ac.university_id) if ac is not None and ac.university_id else None,
        int(am.major_id) if am.major_id else None,
        (am.candidate_type or '').strip(),
        (am.major_direction or '').strip(),
        (am.target_region or '').strip(),
    )


def load_year_data(am, year):
    """按 `row_combo(am)` ＋ `year` 取**指定年份**的招生数据行。

    🔴 `AdmissionData` **没有年份字段**，年份只能经
       `AdmissionMajorCode.admission_code.admission_year` 过滤。
       ⇒ **严禁** `AdmissionData.objects.filter(admission_major=major).first()`
       这种无年份取行 —— 表内一旦按年堆多行，取到哪年就是不确定的。

    Args:
        am: 基准 AdmissionMajorCode（提供 combo）
        year: 目标招生年份（int）

    Returns:
        dict 或 None。键固定为：
        `am_id` / `ad_id` / `admission_year` / `planned_enrollment` /
        `admission_rank` / `lowest_score` / `highest_score` / `average_score` /
        `tuition_fee` / `remarks` / `ambiguous`
        数值字段解析失败或缺失时为 None（**不填 0、不猜**）；
        `tuition_fee` / `remarks` 原样透传（CharField，由调用方决定 str/parse）。
        同 combo 同年在库里存在多行时取 `id` 最小者并在 `ambiguous=True` 标记。
    """
    if am is None or year is None:
        return None
    key = row_combo(am)
    if key is None or key[0] is None or key[1] is None:
        return None
    cond = Q(admission_code__admission_year=year,
             admission_code__university_id=key[0],
             major_id=key[1],
             candidate_type=key[2])
    # 🔴 major_direction / target_region 在库里是 3 态（NULL / 空串 / 值）：实测
    #    24,057 行中 direction 为 NULL 23,395 行、target_region 为 NULL 23,493 行，空串 0 行。
    #    row_combo 已把 None 归一为空串，故空键必须同时匹配 NULL 与空串，
    #    否则等值空串条件在 MySQL 下匹配 0 行（VERIFY-19 三态不可跳过）。
    for _f, _v in (('major_direction', key[3]), ('target_region', key[4])):
        if _v:
            cond &= Q(**{_f: _v})
        else:
            cond &= (Q(**{_f: ''}) | Q(**{_f + '__isnull': True}))
    cand = (AdmissionMajorCode.objects
            .filter(cond)
            .select_related('admission_code')
            .order_by('id'))
    # 🔴 必须显式 order_by('id')：Meta.ordering 的列会被并入 SELECT，
    #    在需要去重时会让 .distinct() 失效。
    picked = None
    extra = 0
    for m in cand:
        row = (AdmissionData.objects.filter(admission_major=m).order_by('id').first())
        if row is None:
            continue
        if picked is None:
            picked = (m, row)
        else:
            extra += 1
    if picked is None:
        return None
    m, row = picked
    return {
        'am_id': m.id,
        'ad_id': row.id,
        'admission_year': year,
        'planned_enrollment': _as_int(getattr(row, 'planned_enrollment', None)),
        'admission_rank': _as_int(getattr(row, 'admission_rank', None)),
        'lowest_score': _as_float(getattr(row, 'lowest_score', None)),
        'highest_score': _as_float(getattr(row, 'highest_score', None)),
        'average_score': _as_float(getattr(row, 'average_score', None)),
        'tuition_fee': getattr(row, 'tuition_fee', None),
        'remarks': getattr(row, 'remarks', None),
        'ambiguous': extra > 0,
    }


def _as_int(v):
    """CharField/数值混存 → int；解析不出返回 None（不填 0）。"""
    if v is None or v == '':
        return None
    try:
        return int(float(str(v).strip()))
    except (TypeError, ValueError):
        return None


def _as_float(v):
    if v is None or v == '':
        return None
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return None


def fmt_num(v):
    """数值 → 展示字符串：整数值不留 ".0"，小数去尾零；空 → None。

    录取库的分数/位次/计划字段均为 CharField，经 `_as_float` 后变 float，
    直接 str() 会产出 "646.0"，前端按原样渲染。
    ⇒ 凡经 load_year_data 取值、要写进 content 的数值一律走本函数，
      **禁 `str()` / f-string 直转**。
    """
    if v is None or v == '' or isinstance(v, bool):
        return None
    if isinstance(v, int):
        return str(v)
    f = _as_float(v)
    if f is None:
        s = str(v).strip()
        return s or None
    if f != f or f in (float('inf'), float('-inf')):
        return None
    if f.is_integer():
        return str(int(f))
    return ('%.4f' % f).rstrip('0').rstrip('.') or None


def load_year_totals(exam_type, candidate_types, years, province=None):
    """一分一段表尾累计人数的唯一实现（位次百分位的分母）。

    `total_candidates` ＝该 (省份, 考试类型, 考生类别, 年份) 一分一段表的**最大累计人数**，
    即达到该年该类别最低记录分数线的总人数。用于把投档位次折算成跨年可比的百分位：
        share = admission_rank / total_candidates

    🔴 必须按 `candidate_type` 分别取：福建 GK 物理类（WL）2025 表尾 192096、
       历史类（LS）2025 表尾 60252，混用会让百分位差近 3 倍。
    🔴 VE 无一分一段表（BC-1）⇒ 返回空字典；调用方落 None，**禁编造分母**。
    🔴 只查表、不换算；`province` 缺省取表默认值（当前库内只有福建）。

    Returns:
        dict: `{(candidate_type, year): int}`；无数据的组合不出现键。
    """
    cts = sorted({str(c).strip() for c in (candidate_types or []) if c})
    yrs = sorted({int(y) for y in (years or []) if y})
    et = str(exam_type or '').strip()
    if not (cts and yrs and et):
        return {}
    from core_data.models import ScoreRankTable
    qs = (ScoreRankTable.objects
          .filter(province=province or ScoreRankTable.PROVINCE_DEFAULT,
                  exam_type=et,
                  candidate_type__in=cts,
                  admission_year__in=yrs)
          .values('candidate_type', 'admission_year')
          .annotate(total=Max('cumulative')))
    return {(r['candidate_type'], int(r['admission_year'])): r['total']
            for r in qs if r['total']}
