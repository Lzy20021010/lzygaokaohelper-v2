from core_data.models import *
from common.utils.CacheManager import CacheManager
from django.http import JsonResponse
import logging

logger = logging.getLogger(__name__)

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

def get_candidate_types(request):
    admission_code_id = request.GET.get('admission_code_id')
    
    logger.info("收到考生类别选项查询请求", extra={
        'client_ip': _get_client_ip(request),
        'user_agent': request.META.get('HTTP_USER_AGENT', '')[:100],
        'admission_code_id': admission_code_id
    })
    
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

def get_admission_codes(request):
    admission_year = request.GET.get('admission_year')
    exam_type = request.GET.get('exam_type')
    
    logger.info("收到招生代码查询请求", extra={
        'client_ip': _get_client_ip(request),
        'user_agent': request.META.get('HTTP_USER_AGENT', '')[:100],
        'admission_year': admission_year,
        'exam_type': exam_type
    })
    
    if not admission_year or not exam_type:
        logger.warning("缺少必要参数", extra={
            'missing_params': [k for k, v in [('admission_year', admission_year), ('exam_type', exam_type)] if not v]
        })
        return JsonResponse({'error': '缺少 admission_year 或 exam_type 参数'}, status=400)

    # 使用缓存方法获取数据
    admission_codes = AdmissionCode.get_by_year_exam_cached(admission_year, exam_type)
    
    logger.info("成功获取招生代码列表", extra={
        'admission_year': admission_year,
        'exam_type': exam_type,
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