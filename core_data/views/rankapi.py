"""core_data 只读视图：按位次/分数反查可报院校专业（API-R1）。"""
import math
import logging

from django.db.models import Q
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from core_data.models import (AdmissionCode, AdmissionData, ScoreRankTable)
from core_data.services.ref_data import (
    calc_ref_rank, calc_ref_score, load_year_totals)
from core_data.services.band import DEFAULT_RANK_WINDOW, DEFAULT_SCORE_WINDOW, band_of

logger = logging.getLogger(__name__)

DEFAULT_LIMIT = 100
MAX_LIMIT = 300
DEFAULT_YEAR_COUNT = 3

# T42：分数区间筛选键（与 T41 criteria 同名同义，禁另起一套）
RANGE_FILTER_KEYS = ('lowest_score_min', 'lowest_score_max',
                     'ref_score_min', 'ref_score_max')

# 档位配额权重（API-R1-FIX）：按档位分配 limit，而不是全局按接近度取前 limit 条。
# 依据：典型 40 个志愿的梯度配比约「冲 10 / 稳 12 / 保 14 / 垫 4」，四档取整后为 25/30/35/10。
BAND_QUOTA = (
    ('rush', 0.25),
    ('stable', 0.30),
    ('safe', 0.35),
    ('pillow', 0.10),
)
# 某档候选不足以填满配额时，缺口按此顺序补给其他仍有剩余的档：
# 先补「稳」（决策主体），再补「保」（兜底主体），再补「冲」（可冲可不冲），最后才补「垫」（垫多无益）。
BAND_REFILL_ORDER = ('stable', 'safe', 'rush', 'pillow')

# ===== W14-3：招生类别派生口径 =====
# project_name 是「招生项目名称」，一所院校可有多个项目，以后缀括号区分（RAG-META-CONTRACT 口径）。
# 6 类为业务定稿（Lzy 2026-11-09 22:10）：乡镇林业站定向/国有林场定向 → 定向专业；面向某市 → 面向招生。
# 匹配用 icontains 多关键字 OR，一条项目可同时命中多类（如「定向专业，高本贯通」）。
CANDIDATE_CATEGORY_KEYWORDS = {
    '高本贯通': ('高本贯通',),
    '定向专业': ('定向专业', '国有林场定向', '乡镇林业站定向'),
    '闽台合作': ('闽台合作',),
    '中外合作': ('中外合作',),
    '公费师范': ('公费师范',),
    '面向招生': ('面向',),
}


def _pos_int(value):
    """'119155' -> 119155；''/None/'待定'/'0' -> None"""
    s = str(value).strip() if value is not None else ''
    if not s.isdigit():
        return None
    v = int(s)
    return v if v > 0 else None


def _to_float(value):
    """'5460' -> 5460.0；'待定'/'免费'/None -> None"""
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return None


def _in_ranges(prev_score, ref_score, ranges):
    """T42：闭区间 [lo,hi]；某列无值则该组跳过比较（不排除）。"""
    for prefix, value in (('lowest_score', prev_score), ('ref_score', ref_score)):
        lo = ranges.get(prefix + '_min')
        hi = ranges.get(prefix + '_max')
        if lo is None and hi is None:
            continue
        if value is None:
            continue
        if lo is not None and value < lo:
            return False
        if hi is not None and value > hi:
            return False
    return True


def _load_student(sid):
    from workflow.models.StudentModel import Student   # 延迟导入，见 §1.3
    return Student.objects.filter(id=sid).first()


def _fail(message, status_code=400):
    return Response({'success': False, 'message': message}, status=status_code)


def _normalize_window(raw, default):
    """把入参 window 规整为 ((name, lo, hi), ...)；格式非法返回 None。"""
    if not isinstance(raw, dict):
        return None
    out = []
    for name, d_lo, d_hi in default:
        seg = raw.get(name, (d_lo, d_hi))
        if not isinstance(seg, (list, tuple)) or len(seg) != 2:
            return None
        lo = _to_float(seg[0])
        hi = None if seg[1] is None else _to_float(seg[1])
        if lo is None or (hi is not None and hi <= lo):
            return None
        out.append((name, lo, hi))
    return tuple(out)


def _latest_dict(d, year):
    return {
        'admission_year': year,
        'planned_enrollment': d.planned_enrollment,
        'lowest_score': d.lowest_score,
        'highest_score': d.highest_score,
        'average_score': d.average_score,
        'admission_rank': d.admission_rank,
        'tuition_fee': d.tuition_fee,
    }


def _history_row(d, year, total_candidates=None):
    """history 单点。`total_candidates`＝该年该考生类别一分一段表尾累计人数（位次百分位分母）；
    VE 无一分一段表、查不到 ⇒ None（禁编造）。"""
    return {
        'admission_year': year,
        'admission_data_id': d.id,
        'admission_major_id': d.admission_major_id,
        'planned_enrollment': d.planned_enrollment,
        'lowest_score': d.lowest_score,
        'highest_score': d.highest_score,
        'average_score': d.average_score,
        'admission_rank': d.admission_rank,
        'tuition_fee': d.tuition_fee,
        'total_candidates': total_candidates,
    }


def _prev_dict(d, year):
    return {
        'admission_year': year,
        'planned_enrollment': d.planned_enrollment,
        'highest_score': d.highest_score,
        'lowest_score': d.lowest_score,
        'average_score': d.average_score,
        'admission_rank': d.admission_rank,
        'tuition_fee': d.tuition_fee,
    }




@api_view(['POST'])
@permission_classes([IsAuthenticated])
def rank_recommend(request):
    """按位次/分数反查可报院校专业；每行带跨年 history 与四档 suggest_band（只读）。

    不返回 gradient：梯度仍归 batchPrediction（避免双真相源）。
    """
    payload = request.data if isinstance(request.data, dict) else {}

    # ---- 1. limit：缺省 100；非 int 或 <=0 -> 400；>300 -> 400
    raw_limit = payload.get('limit', DEFAULT_LIMIT)
    if isinstance(raw_limit, bool) or not isinstance(raw_limit, int):
        return _fail('limit 必须为整数')
    if raw_limit <= 0:
        return _fail('limit 必须为正整数')
    if raw_limit > MAX_LIMIT and payload.get('unrestricted') is not True:
        return _fail('limit=%s 超过上限 %s' % (raw_limit, MAX_LIMIT))
    limit = raw_limit

    # ---- 2. 考生上下文
    student = None
    sid = payload.get('student_id')
    if sid is not None:
        sid_int = _pos_int(sid)
        if sid_int is None:
            return _fail('student_id 非法：%r' % (sid,))
        student = _load_student(sid_int)
        if student is None:
            return _fail('考生不存在：student_id=%s' % sid_int, 404)
        if not (request.user.is_superuser
                or getattr(request.user, 'role', None) in ('SA', 'IA')):
            if getattr(request.user, 'role', None) == 'CS' and student.consultant_id != request.user.id:
                return _fail('无权访问该考生', 403)
        exam_type = (student.exam_type or '').strip()
        candidate_type = (student.candidate_type or '').strip()
        if not exam_type or not candidate_type:
            return _fail('考生缺少考试类型或考生类别')
    else:
        exam_type = str(payload.get('exam_type') or '').strip()
        candidate_type = str(payload.get('candidate_type') or '').strip()
        if not exam_type or not candidate_type:
            return _fail('无 student_id 时必须提供 exam_type 与 candidate_type')

    # ---- 3. mode：缺省 GK->rank、VE->score
    mode = str(payload.get('mode') or '').strip().lower()
    if not mode:
        mode = 'score' if exam_type == 'VE' else 'rank'
    if mode not in ('rank', 'score'):
        return _fail("mode 只能是 'rank' 或 'score'")

    # ---- 4/5. 位次与分数
    student_rank = _pos_int(getattr(student, 'rank', None)) if student is not None else None
    student_score = _to_float(getattr(student, 'score', None)) if student is not None else None
    rank_source = 'student' if student_rank is not None else 'none'
    if student is None:
        student_rank = _pos_int(payload.get('rank'))
        student_score = _to_float(payload.get('score'))
        rank_source = 'student' if student_rank is not None else 'none'

    if mode == 'rank':
        if student_rank is None:
            # 位次回填：仅 GK/LS、GK/WL（ScoreRankTable 无 VE 数据，VE 一律不回填）
            back_score = student_score
            if exam_type != 'VE' and back_score is not None:
                converted = ScoreRankTable.objects.filter(
                    province=getattr(student, 'exam_province', None) or 'FJ',
                    exam_type=exam_type,
                    candidate_type=candidate_type,
                    admission_year=getattr(student, 'admission_year', None),
                    score=int(back_score),
                ).values_list('cumulative', flat=True).first()
                converted = _pos_int(converted)
                if converted is not None:
                    student_rank = converted
                    rank_source = 'score_table'
        if student_rank is None:
            return _fail('考生缺少分数与位次，无法推荐')
    else:
        if student_score is None:
            student_score = _to_float(payload.get('score'))
        if student_score is None:
            return _fail('考生缺少分数，无法推荐')

    # ---- 6. data_years：缺省＝库内最新三年（动态取，禁硬编码）
    raw_years = payload.get('data_years')
    if raw_years is None:
        data_years = list(
            AdmissionCode.objects.values_list('admission_year', flat=True)
            .distinct().order_by('-admission_year')[:DEFAULT_YEAR_COUNT])
    else:
        if not isinstance(raw_years, (list, tuple)) or not raw_years:
            return _fail('data_years 必须为非空整数列表')
        data_years = []
        for y in raw_years:
            yi = _pos_int(y)
            if yi is None:
                return _fail('data_years 含非法年份：%r' % (y,))
            data_years.append(yi)
    if not data_years:
        return _fail('库内无可用招生年份，无法推荐')

    # ---- 6b. data_year：候选池的「当年」（API-R1-FIX2）
    # 旧实现把 data_years（三年）的行全部混进候选池，当年已停招的专业也进了推荐，
    # 考生根本报不了。现改为：候选池只收 data_year 一年的行；data_years 仅用于 history。
    # 🔴 注意区分：data_year（单数）＝候选池当年；data_years（复数）＝history 年份集合。
    latest_year = max(data_years)
    raw_dy = payload.get('data_year')
    fallback = False
    if raw_dy is not None:
        dy_int = _pos_int(raw_dy)
        if dy_int is None:
            return _fail('data_year 非法：%r' % (raw_dy,))
        if not AdmissionCode.objects.filter(admission_year=dy_int).exists():
            return _fail('库内无 %s 年招生数据' % dy_int)
        data_year = dy_int                      # 显式指定：库内无该年 ⇒ 400，不静默降级
    else:
        want = _pos_int(getattr(student, 'admission_year', None)) if student is not None else None
        if want is not None and AdmissionCode.objects.filter(admission_year=want).exists():
            data_year = want                    # 考生届次年份库内有数据 ⇒ 用它
        else:
            data_year = latest_year             # 降级到库内最新年
            fallback = want is not None         # 仅「考生有届次但该年无数据」才算降级
    if data_year not in data_years:
        data_years = sorted(data_years + [data_year], reverse=True)

    # ---- 分档窗口
    default_window = DEFAULT_RANK_WINDOW if mode == 'rank' else DEFAULT_SCORE_WINDOW
    window = default_window
    if payload.get('window') is not None:
        window = _normalize_window(payload.get('window'), default_window)
        if window is None:
            return _fail('window 格式非法')

    filters = payload.get('filters') or {}
    if not isinstance(filters, dict):
        return _fail('filters 必须为对象')

    # ---- T42：关闭推荐 + 两组分数区间（键名与 T41 一致）
    unrestricted = payload.get('unrestricted', False)
    if not isinstance(unrestricted, bool):
        return _fail('unrestricted 必须为布尔值')
    score_ranges = {}
    for _k in RANGE_FILTER_KEYS:
        if _k not in filters:
            continue
        _v = filters[_k]
        if isinstance(_v, bool) or _v is None or _v == '':
            continue                       # 空端＝不筛
        _f = _to_float(_v)
        if _f is None or not (0 < _f <= 750):
            return _fail('%s 非法：%r' % (_k, _v))
        score_ranges[_k] = _f
    for _p in ('lowest_score', 'ref_score'):
        _lo = score_ranges.get(_p + '_min')
        _hi = score_ranges.get(_p + '_max')
        if _lo is not None and _hi is not None and _lo > _hi:
            score_ranges[_p + '_min'], score_ranges[_p + '_max'] = _hi, _lo
    if (score_ranges.get('ref_score_min') is not None
            or score_ranges.get('ref_score_max') is not None) and exam_type != 'GK':
        return _fail('当年参考数据筛选只对普通高考开放')

    # ---- 查询：SQL 只做能安全做的（exam_type / candidate_type / data_years 三条件必带）
    qs = (AdmissionData.objects
          .select_related('admission_major__admission_code__university',
                          'admission_major__major')
          .exclude(admission_major__major__isnull=True)          # 对齐 sql_recall.py:95 的挂空口径
          .filter(admission_major__admission_code__exam_type=exam_type,
                  admission_major__candidate_type=candidate_type,
                  admission_major__admission_code__admission_year__in=data_years))

    regions = filters.get('region')
    if regions:
        if isinstance(regions, str):
            regions = [regions]
        qs = qs.filter(admission_major__admission_code__university__region__in=regions)

    # BE-W17-5：education_level 单选 → 多选（与 school_nature 同形；字符串兜底包一层）
    edu_levels = filters.get('education_level')
    if edu_levels:
        if isinstance(edu_levels, str):
            edu_levels = [edu_levels]
        qs = qs.filter(admission_major__admission_code__university__education_level__in=edu_levels)

    natures = filters.get('school_nature')
    if natures:
        if isinstance(natures, str):
            natures = [natures]
        qs = qs.filter(admission_major__admission_code__university__school_nature__in=natures)

    keyword = filters.get('major_keyword')
    if keyword:
        qs = qs.filter(admission_major__major__major_name__icontains=str(keyword).strip())

    # ===== W14-3：新增筛选维度（旧键行为不变，全部可缺省）=====
    def _as_list(v):
        if not v:
            return []
        if isinstance(v, str):
            return [v] if v.strip() else []
        if isinstance(v, (list, tuple)):
            return [str(x).strip() for x in v if str(x).strip()]
        return []

    region_types = _as_list(filters.get('region_type'))
    if region_types:
        qs = qs.filter(
            admission_major__admission_code__university__region_type__in=region_types)

    city_types = _as_list(filters.get('city_type'))
    if city_types:
        qs = qs.filter(
            admission_major__admission_code__university__city_type__in=city_types)

    cities = _as_list(filters.get('city'))
    if cities:
        qs = qs.filter(
            admission_major__admission_code__university__city__in=cities)

    # BE-W20-9：专业大类/小类 单选 → 多选（与同函数内 region_type/city_type/city 同口径）
    major_categories = _as_list(filters.get('major_category'))
    if major_categories:
        qs = qs.filter(
            admission_major__major__major_category__in=major_categories)

    sub_categories = _as_list(filters.get('sub_category'))
    if sub_categories:
        qs = qs.filter(
            admission_major__major__sub_category__in=sub_categories)

    # 招生类别：project_name 后缀派生 ⇒ 只能 SQL 侧 OR 关键字（禁 Python 侧全表遍历）
    cat_values = _as_list(filters.get('candidate_category'))
    if cat_values:
        cat_q = Q()
        hit = False
        for c in cat_values:
            for kw in CANDIDATE_CATEGORY_KEYWORDS.get(c, ()):
                cat_q |= Q(
                    admission_major__admission_code__project_name__icontains=kw)
                hit = True
        if hit:
            qs = qs.filter(cat_q)

    # 综合关键词：院校名 / 专业名 / 招生项目名（与 major_keyword「只搜专业名」互补）
    keyword_all = str(filters.get('keyword') or '').strip()
    if keyword_all:
        qs = qs.filter(
            Q(admission_major__admission_code__university__name__icontains=keyword_all)
            | Q(admission_major__major__major_name__icontains=keyword_all)
            | Q(admission_major__admission_code__project_name__icontains=keyword_all)
        )

    # tuition_max / planned_min：六字段皆 CharField，禁止 SQL 侧比较，一律 Python 侧转数值
    tuition_max = _to_float(filters.get('tuition_max'))
    planned_min = _pos_int(filters.get('planned_min'))

    # ---- 位次百分位分母：该考生类别各年一分一段表尾累计人数（VE 无表 ⇒ 空 ⇒ 落 None）
    year_totals = load_year_totals(
        exam_type, [candidate_type], data_years,
        getattr(student, 'exam_province', None))

    # ---- 聚合：五元组 (univ, major, candidate_type, direction, target_region)
    # API-R1-FIX2：history 收集全部 data_years 的行（按年份去重），
    # 但只有 data_year 当年的行才有资格成为候选（latest）。
    combos = {}
    for d in qs.iterator(chunk_size=1000):
        am = d.admission_major
        ac = am.admission_code
        year = ac.admission_year
        key = (ac.university_id, am.major_id, am.candidate_type,
               am.major_direction or '', am.target_region or '')
        slot = combos.get(key)
        if slot is None:
            slot = {'latest': None, 'latest_key': None, 'history': {}}
            combos[key] = slot
        hist = slot['history']
        if year not in hist or am.id > hist[year][0]:
            hist[year] = (am.id, d)       # 同年去重：取 admission_major_id 更大者
        if year != data_year:
            continue                      # 🔴 FIX2 核心：非当年行只进 history，不参与候选
        if slot['latest'] is None or (year, am.id) > slot['latest_key']:
            slot['latest'] = d            # 取最新年；同年取 admission_major_id 更大者
            slot['latest_key'] = (year, am.id)

    # ---- 分档 + 过滤
    # T42 关闭推荐：只放开首档下界，其余三档边界不动；仍调同一个 band_of
    open_window = tuple(
        (name, (float('-inf') if i == 0 else lo), hi)
        for i, (name, lo, hi) in enumerate(window))
    eff_window = open_window if unrestricted else window
    items = []
    excluded = {'no_metric': 0, 'out_of_window': 0, 'score_range': 0}

    for slot in combos.values():
        latest = slot['latest']
        if latest is None:                # 🔴 FIX2：该组在 data_year 无数据 ⇒ 不是候选
            continue
        am = latest.admission_major
        ac = am.admission_code
        uni = ac.university
        year = ac.admission_year

        # T42：前一年录取分与当年参考分（区间筛选与返回共用，避免重复折算）
        prev_slot = slot['history'].get(data_year - 1)
        prev_d = prev_slot[1] if prev_slot else None
        ref_rank = calc_ref_rank(
            _pos_int(prev_d.admission_rank) if prev_d is not None else None,
            exam_type, candidate_type, data_year, mode)
        ref_score = calc_ref_score(ref_rank, exam_type, candidate_type, data_year)
        if score_ranges:
            prev_score = _to_float(prev_d.lowest_score) if prev_d else None
            if not _in_ranges(prev_score, ref_score, score_ranges):
                excluded['score_range'] += 1
                continue

        if tuition_max is not None:
            fee = _to_float(latest.tuition_fee)
            if fee is not None and fee > tuition_max:
                continue                  # 未知（待定/免费）不等于超标，保留该行
        if planned_min is not None:
            planned = _pos_int(latest.planned_enrollment)
            if planned is None or planned < planned_min:
                continue

        if mode == 'rank':
            row_rank = _pos_int(latest.admission_rank)
            if row_rank is None:
                excluded['no_metric'] += 1      # 如实统计，关闭推荐时保留该行、不排除
                if not unrestricted:
                    continue
            ratio = (round(row_rank / float(student_rank), 6)
                     if row_rank is not None else None)
            band = band_of(ratio, eff_window) if ratio is not None else None
            rank_ratio, score_gap = ratio, None
            sort_metric = abs(math.log(ratio)) if ratio is not None else float('inf')
        else:
            low = _to_float(latest.lowest_score)
            if low is None:
                excluded['no_metric'] += 1      # 如实统计，关闭推荐时保留该行、不排除
                if not unrestricted:
                    continue
            gap = (round(float(student_score) - low, 6)
                   if low is not None else None)
            band = band_of(gap, eff_window) if gap is not None else None
            rank_ratio, score_gap = None, gap
            sort_metric = abs(gap) if gap is not None else float('inf')

        if band is None and not unrestricted:
            # 低于下限或落在窗口之外：排除，不清零整批
            excluded['out_of_window'] += 1
            continue

        hist = sorted((y, mid, d) for y, (mid, d) in slot['history'].items())
        items.append({
            'admission_major_id': am.id,
            'admission_data_id': latest.id,
            'admission_year': year,
            'university': {
                'id': uni.id,
                'name': uni.name,
                'education_level': uni.education_level,
                'school_nature': uni.school_nature,
                'region': uni.region,
                'city': uni.city,
                'region_type': uni.region_type,
                'city_type': uni.city_type,
            },
            'major': {
                'name': am.major.major_name if am.major_id else None,
                'direction': am.major_direction or None,
                'target_region': am.target_region or None,
                'candidate_type_display': am.get_candidate_type_display(),
                'major_category': am.major.major_category if am.major_id else None,
                'sub_category': am.major.sub_category if am.major_id else None,
            },
            'latest': _latest_dict(latest, year),
            'history': [
                _history_row(d, y, year_totals.get((candidate_type, y)))
                for y, _mid, d in hist],
            'rank_ratio': rank_ratio,
            'score_gap': score_gap,
            'suggest_band': band,
            'project_code': ac.project_code,
            'project_name': ac.project_name,
            'major_code': am.major_code,
            'prev_year': _prev_dict(prev_d, data_year - 1) if prev_d else None,
            'ref_rank': ref_rank,
            'ref_score': ref_score,
            '_sort_metric': sort_metric,
            '_sort_name': uni.name or '',
        })

    # ---- 分档配额截断（API-R1-FIX）
    # 旧实现按 |ln(ratio)| 全局升序 + items[:limit]，只截得到 ratio≈1 的窄带，
    # 四档中仅 stable 有货，冲/保/垫被整体截掉（limit=300 时 300 条全 stable）。
    # 现改为：先按档位分桶 → 桶内按接近度排序 → 按配额抽取 → 缺口按 BAND_REFILL_ORDER 补位。
    buckets = {name: [] for name, _lo, _hi in window}
    buckets['__none__'] = []          # T42：关闭推荐时无档位行也返回（前端按既有空档渲染）
    for it in items:
        buckets[it['suggest_band'] or '__none__'].append(it)
    for name in buckets:
        buckets[name].sort(key=lambda it: (it['_sort_metric'], it['_sort_name'], it['admission_major_id']))

    # 四档总数：截断前统计，供前端组头计数与「本档暂无候选」判断
    band_counts = {name: len(buckets[name]) for name, _lo, _hi in window}

    if unrestricted:
        # T42：关闭推荐 ⇒ 不配额、不截断，全量返回（仍按档顺序 + 桶内接近度排序）
        items = [it for name, _lo, _hi in window for it in buckets[name]]
        items.extend(buckets['__none__'])
    else:
        quota = {name: int(limit * weight) for name, weight in BAND_QUOTA}
        picked = []
        for name, _lo, _hi in window:            # 输出顺序固定：rush → stable → safe → pillow
            picked.extend(buckets[name][:quota[name]])
        left = limit - len(picked)               # 名额盈余（某档不足）或配额取整余数
        if left > 0:
            for name in BAND_REFILL_ORDER:
                if left <= 0:
                    break
                extra = buckets[name][quota[name]:quota[name] + left]
                picked.extend(extra)
                left -= len(extra)
        items = picked
    for it in items:
        it.pop('_sort_metric', None)
        it.pop('_sort_name', None)

    logger.info('rank_recommend 完成', extra={
        'mode': mode, 'exam_type': exam_type, 'candidate_type': candidate_type,
        'data_years': data_years, 'data_year': data_year, 'fallback': fallback,
        'count': len(items), 'band_counts': band_counts,
        'excluded': excluded,
    })

    return Response({
        'success': True,
        'student_context': {
            'rank': student_rank,
            'score': int(student_score) if student_score is not None and float(student_score).is_integer() else student_score,
            'exam_type': exam_type,
            'candidate_type': candidate_type,
            'mode': mode,
            'rank_source': rank_source,
        },
        'data_years_used': data_years,
        'data_year': data_year,
        'fallback': fallback,
        'count': len(items),
        'unrestricted': unrestricted,
        'band_counts': band_counts,
        'excluded': excluded,
        'items': items,
    })
