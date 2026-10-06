from common.utils.CacheManager import CacheManager
from django.contrib import admin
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
        logger.debug("获取考试类型选项")
        return [
            ('GK', '普通高考'),
            ('VE', '高职分类考试'),
        ]

class CandidateTypeFilter(admin.SimpleListFilter):
    title = '考生类别'
    parameter_name = 'candidate_type'

    def lookups(self, request, model_admin):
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
        # 使用缓存获取专业大类列表
        cache_key = CacheManager.get_key('core_data', 'major_catalog', 'filter:categories')
        
        # 尝试从缓存获取
        categories = CacheManager.get(cache_key)
        if categories:
            logger.info("专业大类过滤器命中缓存", extra={'cache_key': cache_key})
            return categories
        
        # 查询数据库
        logger.debug("专业大类过滤器未命中缓存，查询数据库")
        categories_query = MajorCatalog.objects.values_list('major_category', flat=True).distinct()
        categories = [(category, category) for category in sorted(set(categories_query))]
        
        # 使用模块默认超时时间
        timeout = CacheManager.get_module_timeout('core_data')
        CacheManager.set(cache_key, categories, timeout=timeout)
        logger.info("专业大类过滤器结果已写入缓存", extra={
            'cache_key': cache_key,
            'timeout': timeout,
            'category_count': len(categories)
        })
        
        return categories

# 专业小类过滤器
class SubCategoryFilter(GenericUniversityFilter):
    title = '专业小类'
    parameter_name = 'major__sub_category'  # 保持不变

    def lookups(self, request, model_admin):
        # 使用缓存获取专业小类列表
        cache_key = CacheManager.get_key('core_data', 'major_catalog', 'filter:sub_categories')
        
        # 尝试从缓存获取
        sub_categories = CacheManager.get(cache_key)
        if sub_categories:
            logger.info("专业小类过滤器命中缓存", extra={'cache_key': cache_key})
            return sub_categories
        
        # 查询数据库
        logger.debug("专业小类过滤器未命中缓存，查询数据库")
        sub_categories_query = MajorCatalog.objects.values_list('sub_category', flat=True).distinct()
        sub_categories = [(sub_category, sub_category) for sub_category in sorted(set(sub_categories_query))]
        
        # 使用模块默认超时时间
        timeout = CacheManager.get_module_timeout('core_data')
        CacheManager.set(cache_key, sub_categories, timeout=timeout)
        logger.info("专业小类过滤器结果已写入缓存", extra={
            'cache_key': cache_key,
            'timeout': timeout,
            'subcategory_count': len(sub_categories)
        })
        
        return sub_categories