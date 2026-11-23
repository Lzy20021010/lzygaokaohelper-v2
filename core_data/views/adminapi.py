from core_data.models import *
from common.utils.CacheManager import CacheManager
from django.http import JsonResponse
import logging
from rest_framework.decorators import api_view, permission_classes, authentication_classes
from rest_framework.authentication import SessionAuthentication
from user_role.authentication import BearerTokenAuthentication
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.db.models import Q
from types import SimpleNamespace
from datetime import datetime

from core_data.models.AdmissionCodeModel import split_batches
from core_data.models.AdmissionMajorGroupModel import subject_display

logger = logging.getLogger(__name__)

@api_view(['GET'])
@permission_classes([IsAuthenticated])
@authentication_classes([BearerTokenAuthentication, SessionAuthentication])
def unified_university_api(request):
    exam_type = request.GET.get('exam_type')
    region = request.GET.get('region')
    level = request.GET.get('level')
    governing_body = request.GET.get('governing_body')
    selected_university_id = request.GET.get('selected_university_id')
    is_edit_mode = request.GET.get('is_edit_mode') == 'true'
    
    # 记录请求日志
    logger.info("收到统一院校查询请求", extra={
        'client_ip': _get_client_ip(request),
        'user_agent': request.META.get('HTTP_USER_AGENT', '')[:100],
        'exam_type': exam_type,
        'region': region,
        'level': level,
        'selected_university_id': selected_university_id,
        'is_edit_mode': is_edit_mode
    })
    
    # 生成缓存键（基于所有参数）
    cache_key = CacheManager.get_key(
        'core_data',
        'api',
        f'unified_university:e{exam_type}:r{region}:l{level}:s{selected_university_id}:m{is_edit_mode}'
    )
    
    # 尝试从缓存获取
    cached_result = CacheManager.get(cache_key)
    if cached_result:
        logger.info("统一院校查询命中缓存", extra={'cache_key': cache_key})
        return JsonResponse(cached_result, safe=False)

    # 编辑模式下，优先使用选中院校的实际信息
    if is_edit_mode and selected_university_id:
        try:
            selected_university = University.objects.get(id=selected_university_id)
            # 使用选中院校的实际地区和层次
            region = selected_university.region
            level = selected_university.education_level
            # 编辑模式下，如果有选中的院校，不使用 governing_body 过滤
            governing_body = None
            logger.debug("编辑模式下使用选中院校的实际信息", extra={
                'selected_university_id': selected_university_id,
                'actual_region': region,
                'actual_level': level
            })
        except University.DoesNotExist:
            logger.warning("编辑模式下未找到指定的院校", extra={'selected_university_id': selected_university_id})
            # 如果找不到院校，才使用传入的参数或默认值
            if not region:
                region = get_default_region(exam_type)
            if not level:
                level = get_default_level(exam_type)
    
    # 新增模式下使用传入的参数或默认值
    if not is_edit_mode:
        if not region:
            region = get_default_region(exam_type)
            logger.debug("新增模式下使用默认地区", extra={'default_region': region})
        if not level:
            level = get_default_level(exam_type)
            logger.debug("新增模式下使用默认层次", extra={'default_level': level})

    filters = build_filters(region, level, exam_type, governing_body)
    logger.debug("构建查询过滤条件", extra={'filters': filters})
    
    # 使用缓存方法获取院校列表
    universities = University.get_list_cached(filters)
    logger.debug("成功获取院校列表", extra={'university_count': len(universities)})
    
    # 使用缓存方法获取地区和层次
    regions = get_unique_regions()
    levels = get_unique_levels()
    logger.debug("成功获取唯一地区和层次", extra={'region_count': len(regions), 'level_count': len(levels)})

    # 直接从字典列表中获取 id 和 name
    result = {
        'universities': [{'id': u['id'], 'name': u['name']} for u in universities],
        'regions': regions,
        'levels': levels,
    }

    # 在编辑模式下，通过院校ID获取实际的地区和办学层次
    if is_edit_mode and selected_university_id:
        # 使用缓存方法获取院校信息
        selected_university = University.get_cached(selected_university_id)
        if selected_university:
            result['selected_region'] = selected_university['region']
            result['selected_level'] = selected_university['education_level']
            logger.debug("成功获取选中院校的实际地区和层次", extra={
                'selected_university_id': selected_university_id,
                'selected_region': result['selected_region'],
                'selected_level': result['selected_level']
            })
        else:
            # 如果缓存未命中，使用默认值
            result['selected_region'] = region
            result['selected_level'] = level
            logger.warning("选中院校信息未命中缓存，使用默认值", extra={
                'selected_university_id': selected_university_id,
                'fallback_region': region,
                'fallback_level': level
            })
        add_selected_university_info(result, selected_university_id)
    else:
        # 新增模式下使用传入的参数或默认值
        result['selected_region'] = region
        result['selected_level'] = level

    # 写入缓存（使用模块默认超时时间）
    timeout = CacheManager.get_module_timeout('core_data')
    CacheManager.set(cache_key, result, timeout=timeout)
    logger.info("统一院校查询结果已写入缓存", extra={
        'cache_key': cache_key,
        'timeout': timeout,
        'result_summary': {
            'university_count': len(result['universities']),
            'region_count': len(result['regions']),
            'level_count': len(result['levels'])
        }
    })

    return JsonResponse(result, safe=False)

@api_view(['GET'])
@permission_classes([IsAuthenticated])
@authentication_classes([BearerTokenAuthentication, SessionAuthentication])
def get_candidate_types(request):
    admission_code_id = request.GET.get('admission_code_id')
    
    logger.info("收到考生类别选项查询请求", extra={
        'client_ip': _get_client_ip(request),
        'user_agent': request.META.get('HTTP_USER_AGENT', '')[:100],
        'admission_code_id': admission_code_id
    })
    
    exam_type = (request.GET.get('exam_type') or '').strip().upper()
    year_raw = (request.GET.get('admission_year') or '').strip()
    if not admission_code_id and exam_type in ('GK', 'VE'):
        stub = SimpleNamespace(
            exam_type=exam_type,
            admission_year=int(year_raw) if year_raw.isdigit() else datetime.now().year,
        )
        choices = list(AdmissionMajorCode().get_candidate_type_choices(stub))
        return JsonResponse({'choices': choices})

    if not admission_code_id:
        logger.warning("缺少必要参数", extra={'missing_param': 'admission_code_id'})
        return JsonResponse({'error': '缺少 admission_code_id 参数'}, status=400)

    try:
        admission_code = AdmissionCode.objects.get(id=admission_code_id)
        temp_obj = AdmissionMajorCode(admission_code=admission_code)
        choices = temp_obj.get_candidate_type_choices()
        
        logger.info("成功获取考生类别选项", extra={
            'admission_code_id': admission_code_id,
            'choices_count': len(choices),
            'choices': choices
        })
        
        return JsonResponse({'choices': choices})
    except AdmissionCode.DoesNotExist:
        logger.warning("未找到对应的招生代码", extra={'admission_code_id': admission_code_id})
        return JsonResponse({'error': '未找到对应的 AdmissionCode'}, status=404)

@api_view(['GET'])
@permission_classes([IsAuthenticated])
@authentication_classes([BearerTokenAuthentication, SessionAuthentication])
def get_admission_codes(request):
    admission_year = request.GET.get('admission_year')
    exam_type = request.GET.get('exam_type')
    province = request.GET.get('province')
    
    logger.info("收到招生代码查询请求", extra={
        'client_ip': _get_client_ip(request),
        'user_agent': request.META.get('HTTP_USER_AGENT', '')[:100],
        'admission_year': admission_year,
        'exam_type': exam_type,
        'province': province
    })
    
    if not admission_year or not exam_type:
        logger.warning("缺少必要参数", extra={
            'missing_params': [k for k, v in [('admission_year', admission_year), ('exam_type', exam_type)] if not v]
        })
        return JsonResponse({'error': '缺少 admission_year 或 exam_type 参数'}, status=400)

    # 使用缓存方法获取数据
    admission_codes = AdmissionCode.get_by_year_exam_cached(admission_year, exam_type, province)

    batch = (request.GET.get('batch') or '').strip().upper()
    if batch:
        admission_codes = [row for row in admission_codes
                           if batch in split_batches(row.get('batch'))]
    
    logger.info("成功获取招生代码列表", extra={
        'admission_year': admission_year,
        'exam_type': exam_type,
        'province': province,
        'batch': batch,
        'code_count': len(admission_codes)
    })
    
    return JsonResponse(admission_codes, safe=False)

# 辅助函数
def get_default_region(exam_type):
    default_region = '福建' if exam_type != 'VE' else None
    logger.debug("获取默认地区", extra={'exam_type': exam_type, 'default_region': default_region})
    return default_region

def get_default_level(exam_type):
    if exam_type == 'GK':
        default_level = 'UG'
    elif exam_type == 'VE':
        default_level = 'JC'
    else:
        default_level = None
    logger.debug("获取默认层次", extra={'exam_type': exam_type, 'default_level': default_level})
    return default_level

def build_filters(region, level, exam_type, governing_body):
    filters = {}
    if region:
        filters['region'] = region
    if level:
        filters['education_level'] = level
    # 高职分类考试必须限定为福建省或福建省教育厅主管的院校
    if exam_type == 'VE':
        if governing_body:
            # 使用传入的主管单位参数
            filters['governing_body__in'] = governing_body.split(',')
        else:
            # 默认限定为福建省和福建省教育厅
            filters['governing_body__in'] = ['福建省', '福建省教育厅']
    logger.debug("构建查询过滤器", extra={'filters': filters})
    return filters

def get_unique_regions():
    # 使用缓存获取唯一地区列表
    regions = University.get_unique_regions_cached()
    logger.debug("获取唯一地区列表", extra={'region_count': len(regions)})
    return regions

def get_unique_levels():
    # 使用缓存获取唯一层次列表
    levels = University.get_unique_levels_cached()
    logger.debug("获取唯一层次列表", extra={'level_count': len(levels)})
    return levels

def add_selected_university_info(result, selected_university_id):
    try:
        # 使用缓存获取院校信息
        selected_university = University.get_cached(selected_university_id)
        if selected_university:
            result['selected_university'] = {
                'id': selected_university['id'],
                'name': selected_university['name']
            }
            logger.debug("添加选中院校信息", extra={
                'selected_university_id': selected_university_id,
                'selected_university_name': selected_university['name']
            })
    except University.DoesNotExist:
        logger.warning("添加选中院校信息时未找到院校", extra={'selected_university_id': selected_university_id})
        pass

# 获取客户端真实IP
def _get_client_ip(request):
    x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
    if x_forwarded_for:
        ip = x_forwarded_for.split(',')[0]
    else:
        ip = request.META.get('REMOTE_ADDR')
    return ip
# ============================================================
# M4-FE-10pre · 招生专业查询接口（只读）· 2026-10-27 追加
# GET /core_data/api/admission-majors/?admission_code_id=<int>[&search=<str>][&limit=<int>]
# 返回指定招生院校（项目）下全部招生专业（8 键，含 major_name）。本笔不改任何现有函数体。
# ============================================================


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def admission_majors_api(request):
    # 缺参校验
    admission_code_id = request.GET.get('admission_code_id')
    if admission_code_id is None or admission_code_id == '':
        return Response(
            {"success": False, "message": "缺少必要参数：admission_code_id"},
            status=400,
        )

    # 类型校验
    try:
        admission_code_id = int(admission_code_id)
    except (ValueError, TypeError):
        return Response(
            {"success": False, "message": "admission_code_id 必须为整数"},
            status=400,
        )

    # 只读查询，select_related('major') 避免 N+1
    queryset = AdmissionMajorCode.objects.filter(
        admission_code_id=admission_code_id
    ).select_related('major')

    # 可选 search：三字段 OR icontains
    search = request.GET.get('search')
    if search:
        queryset = queryset.filter(
            Q(major__major_name__icontains=search)
            | Q(major_direction__icontains=search)
            | Q(major_code__icontains=search)
        )

    # 可选 limit：默认 500，上限 500，不做分页
    limit = 500
    raw_limit = request.GET.get('limit')
    if raw_limit:
        try:
            parsed_limit = int(raw_limit)
        except (ValueError, TypeError):
            parsed_limit = None
        if parsed_limit is not None and parsed_limit > 0:
            limit = parsed_limit
    if limit > 500:
        limit = 500

    # 稳定排序
    queryset = queryset.order_by('candidate_type', 'major_code')[:limit]

    # 只输出原始字段，不做什么兜底拼接（兜底由前端做）
    data = [
        {
            'id': mc.id,
            'major_code': mc.major_code,
            'major_name': mc.major.major_name if mc.major else None,
            'major_id': mc.major_id,
            'major_direction': mc.major_direction,
            'target_region': mc.target_region,
            'candidate_type': mc.candidate_type,
            'candidate_type_display': mc.get_candidate_type_display(),
        }
        for mc in queryset
    ]

    return Response({"success": True, "count": len(data), "data": data}, status=200)

@api_view(['GET'])
@permission_classes([IsAuthenticated])
@authentication_classes([BearerTokenAuthentication, SessionAuthentication])
def admission_major_groups_api(request):
    """专业组候选：按招生院校（项目）+ 考生类别收窄。

    仅普通高考且含本科批的项目有专业组；其余情况返回空列表（不报错）。
    """
    raw = request.GET.get('admission_code_id')
    if raw is None or raw == '':
        return Response({"success": False, "message": "缺少必要参数：admission_code_id"}, status=400)
    try:
        admission_code_id = int(raw)
    except (TypeError, ValueError):
        return Response({"success": False, "message": "admission_code_id 必须为整数"}, status=400)

    admission_code = AdmissionCode.objects.filter(pk=admission_code_id).first()
    if admission_code is None:
        return Response({"success": False, "message": "招生院校（项目）不存在"}, status=404)

    if (admission_code.exam_type or '') != 'GK' or 'BK' not in split_batches(admission_code.batch):
        return Response({"success": True, "count": 0, "data": []}, status=200)

    queryset = AdmissionMajorGroup.objects.filter(admission_code_id=admission_code_id)
    candidate_type = (request.GET.get('candidate_type') or '').strip().upper()
    if candidate_type:
        queryset = queryset.filter(candidate_type=candidate_type)

    data = [
        {
            'id': group.id,
            'group_code': group.group_code,
            'subject_requirement': group.subject_requirement,
            'subject_requirement_display': subject_display(group.subject_requirement),
            'candidate_type': group.candidate_type,
            'candidate_type_display': group.get_candidate_type_display(),
        }
        for group in queryset.order_by('group_code')
    ]
    return Response({"success": True, "count": len(data), "data": data}, status=200)

# ============================================================
# M4-FE-15pre · admission_data_id → admission_major_id 批量映射接口 · 2026-10-27 追加
# POST /core_data/api/admission-data/resolve/
# 入参（JSON body）：{ "admission_data_ids": [1644, 1645, 1660] }
# 出参 200：{ "success": true, "count": 2, "data": [{"admission_data_id": 1644, "admission_major_id": 89}, ...] }
#   - 只返回数据库里真实存在的；查不到的 id 不出现在 data 里，由前端按缺失处理。
#   - count = data 的实际长度，不是入参长度。
# 单次上限 200 条。本笔不改任何现有函数体。
# ============================================================
@api_view(['POST'])
@permission_classes([IsAuthenticated])
def resolve_admission_data_ids(request):
    # 解析入参
    ids = request.data.get('admission_data_ids')
    if ids is None or not isinstance(ids, list):
        return Response(
            {"success": False, "message": "缺少必要参数：admission_data_ids（须为整数数组）"},
            status=400,
        )
    if len(ids) == 0:
        return Response(
            {"success": False, "message": "admission_data_ids 不能为空"},
            status=400,
        )
    if len(ids) > 200:
        return Response(
            {"success": False, "message": f"单次最多 200 条，收到 {len(ids)} 条"},
            status=400,
        )
    # 全部须为整数（布尔不是整数）
    for v in ids:
        if isinstance(v, bool) or not isinstance(v, int):
            return Response(
                {"success": False, "message": "admission_data_ids 须全部为整数"},
                status=400,
            )
    # 单次 ORM 查询，只返回真实存在的（禁 N 次查询）
    rows = AdmissionData.objects.filter(id__in=ids).values('id', 'admission_major_id')
    data = [
        {"admission_data_id": r['id'], "admission_major_id": r['admission_major_id']}
        for r in rows
    ]
    return Response({"success": True, "count": len(data), "data": data}, status=200)
@api_view(['GET'])
@permission_classes([IsAuthenticated])
def preference_options_api(request):
    """UAT-R3[一4]：偏好录入选项（只读聚合）——专业名/省份/省→市映射。"""
    majors = list(
        MajorCatalog.objects.exclude(major_name='')
        .values_list('major_name', flat=True)
        .distinct()
        .order_by('major_name')
    )
    provinces = list(
        University.objects.exclude(region='')
        .values_list('region', flat=True)
        .distinct()
        .order_by('region')
    )
    cities_by_province = {}
    # UAT-R5[(一)<2>]：Meta ordering=['school_code'] 会混入 SELECT 使 distinct 失效 ⇒ 显式 order_by 覆盖
    for region, city in University.objects.exclude(city='').values_list('region', 'city').distinct().order_by('region', 'city'):
        cities_by_province.setdefault(region, []).append(city)
    for k in list(cities_by_province):
        cities_by_province[k] = sorted(cities_by_province[k])
    # UAT-R5[(一)<2>]：大类→小类→专业三级树（数据源＝MajorCatalog 专科目录 19 大类/97 小类/802 专业；
    # 本科目录源数据未入库，导入后另笔扩展，不在本笔范围）
    tree: dict = {}
    codes: dict = {}
    for cat, sub, name, code in MajorCatalog.objects.exclude(major_name='').values_list(
        'major_category', 'sub_category', 'major_name', 'major_code'
    ):
        tree.setdefault(cat, {}).setdefault(sub, set()).add(name)
        # W14-1：键用 (小类, 专业名) 而非专业名——同名专业可能跨小类，禁按名字全局覆盖
        codes[(sub, name)] = (code or '').strip()
    major_tree = [
        {
            'name': cat,
            'subs': [
                {'name': sub, 'majors': sorted(names)}
                for sub, names in sorted(subs.items())
            ],
        }
        for cat, subs in sorted(tree.items())
    ]
    # W14-1：树形展示用（带 6 位专业目录代码）。与 major_tree 同源同序，后端一次算好，
    # 避免前端二次拼装。条目结构 {name, code}；无代码时 code 为空串（不写 null）。
    major_tree_full = [
        {
            'name': cat,
            'subs': [
                {
                    'name': sub,
                    'majors': [
                        {'name': n, 'code': codes.get((sub, n), '')}
                        for n in sorted(names)
                    ],
                }
                for sub, names in sorted(subs.items())
            ],
        }
        for cat, subs in sorted(tree.items())
    ]

    return Response({
        'success': True,
        'data': {
            'majors': majors,
            'provinces': provinces,
            'cities_by_province': cities_by_province,
            'major_tree': major_tree,
            'major_tree_full': major_tree_full,
        },
    })


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def filter_options_api(request):
    """W14-3：候选池筛选选项 + 地域偏好反推表。

    🔴 值域取自模型 choices 与库内实际值，禁前端硬编码。
    🔴 University.Meta.ordering=['school_code'] 会把 ordering 列并入 SELECT 使 .distinct() 失效，
       故所有去重查询必须显式 .order_by() 覆盖（本项目已知坑，勿删）。
    """
    from core_data.models import University
    from .rankapi import CANDIDATE_CATEGORY_KEYWORDS

    region_types = [{'label': label, 'value': value}
                    for value, label in University.REGION_TYPE_CHOICES]
    city_types = [{'label': label, 'value': value}
                  for value, label in University.CITY_TYPE_CHOICES]
    # BE-W17-5：办学性质 / 办学层次码表（前端两个页面原为硬编码，改为一律取此后端值域）
    school_natures = [{'label': label, 'value': value}
                      for value, label in University.SCHOOL_NATURE_CHOICES]
    levels = [{'label': label, 'value': value}
              for value, label in University.EDUCATION_LEVEL_CHOICES]

    rt_by_prv = {}
    for prv, rt in (University.objects.exclude(region='')
                    .values_list('region', 'region_type')
                    .distinct().order_by('region', 'region_type')):
        rt_by_prv.setdefault(prv, []).append(rt)

    ct_by_city = {}
    for city, ct in (University.objects.exclude(city='')
                     .exclude(city_type__isnull=True).exclude(city_type='')
                     .values_list('city', 'city_type')
                     .distinct().order_by('city', 'city_type')):
        ct_by_city.setdefault(city, []).append(ct)

    return Response({
        'success': True,
        'data': {
            'candidate_categories': list(CANDIDATE_CATEGORY_KEYWORDS.keys()),
            'city_type_by_city': ct_by_city,
            'city_types': city_types,
            'levels': levels,
            'region_type_by_province': rt_by_prv,
            'region_types': region_types,
            'school_natures': school_natures,
        },
    })
