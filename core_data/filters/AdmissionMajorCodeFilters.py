from common.utils.CacheManager import CacheManager
from django.contrib import admin
from django.db.models import Max
from types import SimpleNamespace
from core_data.models import AdmissionCode, MajorCatalog, AdmissionMajorCode
import logging

logger = logging.getLogger(__name__)

# 通用过滤器基类
class GenericUniversityFilter(admin.SimpleListFilter):
    def queryset(self, request, queryset):
        if self.value():
            model = queryset.model
            # 动态构建字段路径
            if model.__name__ == 'AdmissionMajorCode':
                # 直接使用 parameter_name，避免重复拼接
                filter_key = self.parameter_name
            elif model.__name__ == 'AdmissionData':
                filter_key = f'admission_major__{self.parameter_name}'
            else:
                logger.warning("不支持的模型类型", extra={'model_name': model.__name__})
                raise ValueError(f"Unsupported model: {model.__name__}")
            
            logger.debug("应用通用过滤器", extra={
                'model': model.__name__,
                'filter_key': filter_key,
                'filter_value': self.value()
            })
            return queryset.filter(**{filter_key: self.value()})
        return queryset

# 招生年份过滤器
class AdmissionYearFilter(GenericUniversityFilter):
    title = '招生年份'
    parameter_name = 'admission_code__admission_year'  # 保持不变

    def lookups(self, request, model_admin):
        # 使用缓存获取年份列表
        cache_key = CacheManager.get_key('core_data', 'admission_code', 'filter:years')
        
        # 尝试从缓存获取
        years = CacheManager.get(cache_key)
        if years:
            logger.info("招生年份过滤器命中缓存", extra={'cache_key': cache_key})
            return years
        
        # 查询数据库
        logger.debug("招生年份过滤器未命中缓存，查询数据库")
        years_query = AdmissionCode.objects.values_list('admission_year', flat=True).distinct()
        years = [(year, year) for year in sorted(set(years_query))]
        
        # 使用模块默认超时时间
        timeout = CacheManager.get_module_timeout('core_data')
        CacheManager.set(cache_key, years, timeout=timeout)
        logger.info("招生年份过滤器结果已写入缓存", extra={
            'cache_key': cache_key,
            'timeout': timeout,
            'year_count': len(years)
        })
        
        return years

# 考试类型过滤器
class ExamTypeFilter(GenericUniversityFilter):
    title = '考试类型'
    parameter_name = 'admission_code__exam_type'  # 保持不变

    def lookups(self, request, model_admin):
        # cascade: province -> exam_type
        province = (request.GET.get('province') or '').strip()
        if province == 'JS':
            return [('GK', '普通高考')]
        return [('GK', '普通高考'), ('VE', '高职分类考试')]


class CandidateTypeFilter(admin.SimpleListFilter):
    title = '考生类别'
    parameter_name = 'candidate_type'

    def lookups(self, request, model_admin):
        # cascade: exam_type (+ year) -> candidate_type
        exam_type = (request.GET.get('admission_code__exam_type') or '').strip()
        year_raw = (request.GET.get('admission_code__admission_year') or '').strip()
        if exam_type in ('GK', 'VE'):
            cache_key = CacheManager.get_key(
                'core_data', 'admission_major_code',
                'filter:candidate_types:%s:%s' % (exam_type, year_raw or 'ALL')
            )
            cached_types = CacheManager.get(cache_key)
            if cached_types:
                return cached_types
            year = year_raw
            if exam_type == 'VE' and not year:
                latest = AdmissionCode.objects.aggregate(y=Max('admission_year')).get('y')
                year = latest or 2026
            stub = SimpleNamespace(
                exam_type=exam_type,
                admission_year=int(year) if str(year).isdigit() else 2026
            )
            options = list(AdmissionMajorCode().get_candidate_type_choices(stub))
            timeout = CacheManager.get_module_timeout('core_data')
            CacheManager.set(cache_key, options, timeout=timeout)
            return options
        # 使用缓存获取考生类别
        cache_key = CacheManager.get_key('core_data', 'admission_major_code', 'filter:candidate_types')
        
        # 尝试从缓存获取
        cached_types = CacheManager.get(cache_key)
        if cached_types:
            logger.info("考生类别过滤器命中缓存", extra={'cache_key': cache_key})
            return cached_types
        
        # 查询数据库并计算
        logger.debug("考生类别过滤器未命中缓存，查询数据库")
        model = model_admin.model
        candidate_types = set()

        if model.__name__ == 'AdmissionData':
            # 针对 AdmissionData 模型：通过 admission_major 反向查询
            admission_majors = AdmissionMajorCode.objects.filter(
                admission_plans__in=model_admin.get_queryset(request)
            ).distinct()
            for major in admission_majors:
                choices = major.get_candidate_type_choices(major.admission_code)
                candidate_types.update(choices)
        elif model.__name__ == 'AdmissionMajorCode':
            # 针对 AdmissionMajorCode 模型：直接查询所有 AdmissionMajorCode 对象
            admission_majors = AdmissionMajorCode.objects.all()
            for major in admission_majors:
                choices = major.get_candidate_type_choices(major.admission_code)
                candidate_types.update(choices)
        else:
            logger.error("不支持的模型类型", extra={'model_name': model.__name__})
            raise ValueError(f"Unsupported model: {model.__name__}")

        candidate_types_list = [(code, name) for code, name in sorted(candidate_types)]
        
        # 使用模块默认超时时间
        timeout = CacheManager.get_module_timeout('core_data')
        CacheManager.set(cache_key, candidate_types_list, timeout=timeout)
        logger.info("考生类别过滤器结果已写入缓存", extra={
            'cache_key': cache_key,
            'timeout': timeout,
            'type_count': len(candidate_types_list)
        })
        
        return candidate_types_list

    def queryset(self, request, queryset):
        if self.value():
            model = queryset.model
            # 动态构建字段路径
            if model.__name__ == 'AdmissionMajorCode':
                filter_key = 'candidate_type'
            elif model.__name__ == 'AdmissionData':
                filter_key = 'admission_major__candidate_type'
            else:
                logger.error("不支持的模型类型", extra={'model_name': model.__name__})
                raise ValueError(f"Unsupported model: {model.__name__}")
            
            logger.debug("应用考生类别过滤器", extra={
                'model': model.__name__,
                'filter_key': filter_key,
                'filter_value': self.value()
            })
            return queryset.filter(**{filter_key: self.value()})
        return queryset

# 专业大类过滤器
class MajorCategoryFilter(GenericUniversityFilter):
    title = '专业大类'
    parameter_name = 'major__major_category'

    def lookups(self, request, model_admin):
        # cascade: education_level -> major_category
        level = (request.GET.get('major__education_level') or '').strip()
        cache_key = CacheManager.get_key(
            'core_data', 'major_catalog', 'filter:categories:%s' % (level or 'ALL')
        )
        cached = CacheManager.get(cache_key)
        if cached:
            return cached
        queryset = MajorCatalog.objects.all()
        if level:
            queryset = queryset.filter(education_level=level)
        categories_query = queryset.values_list('major_category', flat=True).distinct()
        options = [(category, category) for category in sorted(set(categories_query))]
        timeout = CacheManager.get_module_timeout('core_data')
        CacheManager.set(cache_key, options, timeout=timeout)
        return options


class SubCategoryFilter(GenericUniversityFilter):
    title = '专业小类'
    parameter_name = 'major__sub_category'  # 保持不变

    def lookups(self, request, model_admin):
        # cascade: education_level -> major_category -> sub_category
        level = (request.GET.get('major__education_level') or '').strip()
        category = (request.GET.get('major__major_category') or '').strip()
        cache_key = CacheManager.get_key(
            'core_data', 'major_catalog',
            'filter:sub_categories:%s:%s' % (level or 'ALL', category or 'ALL')
        )
        cached = CacheManager.get(cache_key)
        if cached:
            return cached
        queryset = MajorCatalog.objects.all()
        if level:
            queryset = queryset.filter(education_level=level)
        if category:
            queryset = queryset.filter(major_category=category)
        sub_query = queryset.values_list('sub_category', flat=True).distinct()
        options = [(sub, sub) for sub in sorted(set(sub_query))]
        timeout = CacheManager.get_module_timeout('core_data')
        CacheManager.set(cache_key, options, timeout=timeout)
        return options

