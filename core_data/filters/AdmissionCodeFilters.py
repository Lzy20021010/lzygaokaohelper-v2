from common.utils.CacheManager import CacheManager
from django.contrib import admin
from django.utils.translation import gettext_lazy as _
from core_data.models import University
import logging

logger = logging.getLogger(__name__)

class GenericUniversityFilter(admin.SimpleListFilter):
    def queryset(self, request, queryset):
        if self.value():
            model = queryset.model
            # 动态判断模型类型并构建字段路径
            if model.__name__ == 'AdmissionCode':
                filter_key = f'university__{self.parameter_name}'
            elif model.__name__ == 'AdmissionMajorCode':
                filter_key = f'admission_code__university__{self.parameter_name}'
            elif model.__name__ == 'AdmissionData':
                filter_key = f'admission_major__admission_code__university__{self.parameter_name}'
            else:
                logger.warning("不支持的模型类型", extra={'model_name': model.__name__})
                raise ValueError(f"Model {model.__name__} does not support filtering by university.")
            
            logger.debug("应用院校过滤器", extra={
                'model': model.__name__,
                'filter_key': filter_key,
                'filter_value': self.value()
            })
            return queryset.filter(**{filter_key: self.value()})
        return queryset

# 具体过滤器实现
class UniversitySchoolNatureFilter(GenericUniversityFilter):
    title = _('办学性质')
    parameter_name = 'school_nature'

    def lookups(self, request, model_admin):
        logger.debug("获取办学性质选项")
        return (
            ('PU', _('公办')),
            ('PR', _('民办')),
            ('SF', _('中外合作')),
            ('HM', _('港澳合作')),
            ('OB', _('境外分校')),
        )

class UniversityEducationLevelFilter(GenericUniversityFilter):
    title = _('办学层次')
    parameter_name = 'education_level'

    def lookups(self, request, model_admin):
        logger.debug("获取办学层次选项")
        return (
            ('UG', _('本科')),
            ('JC', _('专科')),
        )

class UniversityRegionFilter(GenericUniversityFilter):
    title = _('所在地区')
    parameter_name = 'region'

    def lookups(self, request, model_admin):
        # 使用缓存获取地区列表
        cache_key = CacheManager.get_key('core_data', 'university', 'filter:regions')
        
        # 尝试从缓存获取
        regions = CacheManager.get(cache_key)
        if regions:
            logger.info("所在地区过滤器命中缓存", extra={'cache_key': cache_key})
            return regions
        
        # 查询数据库
        logger.debug("所在地区过滤器未命中缓存，查询数据库")
        regions_query = (
            University.objects
            .filter(region__isnull=False)
            .exclude(region='')
            .values_list('region', flat=True)
            .distinct()
        )
        unique_regions = sorted(set(region.strip() for region in regions_query if region.strip()),key=lambda x: x.encode('gbk'))
        regions = [(region, region) for region in unique_regions]
        
        # 使用模块默认超时时间
        timeout = CacheManager.get_module_timeout('core_data')
        CacheManager.set(cache_key, regions, timeout=timeout)
        logger.info("所在地区过滤器结果已写入缓存", extra={
            'cache_key': cache_key,
            'timeout': timeout,
            'region_count': len(regions)
        })
        
        return regions

class UniversityRegionTypeFilter(GenericUniversityFilter):
    title = _('地区类型')
    parameter_name = 'region_type'

    def lookups(self, request, model_admin):
        # cascade: region -> region_type
        region = (request.GET.get('region') or '').strip()
        cache_key = CacheManager.get_key(
            'core_data', 'university', f'filter:region_types:{region or "ALL"}'
        )
        cached = CacheManager.get(cache_key)
        if cached:
            return cached
        if not region:
            return (
            ('EA', _('东部地区')),
            ('CE', _('中部地区')),
            ('WE', _('西部地区')),
            ('FC', _('福建沿海地区')),
            ('FI', _('福建内陆地区')),
        )
        present = set(
            University.objects.filter(region=region)
            .values_list('region_type', flat=True).distinct()
        )
        options = [(code, label) for code, label in (
            ('EA', _('东部地区')),
            ('CE', _('中部地区')),
            ('WE', _('西部地区')),
            ('FC', _('福建沿海地区')),
            ('FI', _('福建内陆地区')),
        ) if code in present]
        timeout = CacheManager.get_module_timeout('core_data')
        CacheManager.set(cache_key, options, timeout=timeout)
        return options


class UniversityCityTypeFilter(GenericUniversityFilter):
    title = _('城市类型')
    parameter_name = 'city_type'

    def lookups(self, request, model_admin):
        # cascade: region -> region_type -> city_type
        region = (request.GET.get('region') or '').strip()
        region_type = (request.GET.get('region_type') or '').strip()
        cache_key = CacheManager.get_key(
            'core_data', 'university',
            f'filter:city_types:{region or "ALL"}:{region_type or "ALL"}'
        )
        cached = CacheManager.get(cache_key)
        if cached:
            return cached
        if not region and not region_type:
            return (
            ('FT', _('一线城市')),
            ('NF', _('新一线城市')),
            ('ST', _('二线城市')),
            ('TT', _('三线城市')),
            ('FO', _('四线城市')),
            ('FI', _('五线城市')),
        )
        queryset = University.objects.all()
        if region:
            queryset = queryset.filter(region=region)
        if region_type:
            queryset = queryset.filter(region_type=region_type)
        present = set(queryset.values_list('city_type', flat=True).distinct())
        options = [(code, label) for code, label in (
            ('FT', _('一线城市')),
            ('NF', _('新一线城市')),
            ('ST', _('二线城市')),
            ('TT', _('三线城市')),
            ('FO', _('四线城市')),
            ('FI', _('五线城市')),
        ) if code in present]
        timeout = CacheManager.get_module_timeout('core_data')
        CacheManager.set(cache_key, options, timeout=timeout)
        return options


# ============================================================
# BE-W22-01 · 专业目录 / 院校信息库 的联动收窄筛选器
# ============================================================
from core_data.filters.CascadingFilter import CascadingFilter

MAJOR_EDUCATION_LEVEL_CHOICES = (
    ('OG', '普通本科'),
    ('VG', '职业本科'),
    ('JC', '专科'),
)

SCHOOL_NATURE_CHOICES = (
    ('PU', '公办'),
    ('PR', '民办'),
    ('SF', '中外合作'),
    ('HM', '港澳合作'),
    ('OB', '境外分校'),
)

SCHOOL_EDUCATION_LEVEL_CHOICES = (
    ('UG', '本科'),
    ('JC', '专科'),
)

REGION_TYPE_CHOICES = (
    ('EA', '东部地区'),
    ('CE', '中部地区'),
    ('WE', '西部地区'),
    ('FC', '福建沿海地区'),
    ('FI', '福建内陆地区'),
)

CITY_TYPE_CHOICES = (
    ('FT', '一线城市'),
    ('NF', '新一线城市'),
    ('ST', '二线城市'),
    ('TT', '三线城市'),
    ('FO', '四线城市'),
    ('FI', '五线城市'),
)


class MajorCatalogEducationLevelFilter(CascadingFilter):
    title = '学历层次'
    parameter_name = 'education_level'
    field = 'education_level'
    static_choices = MAJOR_EDUCATION_LEVEL_CHOICES


class MajorCatalogCategoryFilter(CascadingFilter):
    title = '学科门类（专业大类）'
    parameter_name = 'major_category'
    field = 'major_category'
    gbk_sort = True


class MajorCatalogSubCategoryFilter(CascadingFilter):
    title = '专业小类'
    parameter_name = 'sub_category'
    field = 'sub_category'
    gbk_sort = True


class UniversitySchoolNatureFilterEx(CascadingFilter):
    title = '办学性质'
    parameter_name = 'school_nature'
    field = 'school_nature'
    static_choices = SCHOOL_NATURE_CHOICES


class UniversityEducationLevelFilterEx(CascadingFilter):
    title = '办学层次'
    parameter_name = 'education_level'
    field = 'education_level'
    static_choices = SCHOOL_EDUCATION_LEVEL_CHOICES


class UniversityGoverningBodyFilter(CascadingFilter):
    title = '主管部门'
    parameter_name = 'governing_body'
    field = 'governing_body'
    gbk_sort = True


class UniversityRegionFilterEx(CascadingFilter):
    title = '所在地区'
    parameter_name = 'region'
    field = 'region'
    gbk_sort = True


class UniversityRegionTypeFilterEx(CascadingFilter):
    title = '所在地区类型'
    parameter_name = 'region_type'
    field = 'region_type'
    static_choices = REGION_TYPE_CHOICES


class UniversityCityFilter(CascadingFilter):
    title = '所在城市'
    parameter_name = 'city'
    field = 'city'
    gbk_sort = True


class UniversityCityTypeFilterEx(CascadingFilter):
    title = '所在城市类型'
    parameter_name = 'city_type'
    field = 'city_type'
    static_choices = CITY_TYPE_CHOICES

# ============================================================
# BE-W22-03 · 招生院校（项目）代码库（AC）联动收窄筛选器
# ============================================================
from common.province import PROVINCE_CHOICES
from core_data.models.AdmissionCodeModel import split_batches

AC_EXAM_TYPE_CHOICES = (
    ('GK', '普通高考'),
    ('VE', '高职分类考试'),
)

AC_BATCH_CHOICES = (
    ('BK', '本科批'),
    ('ZK', '专科批'),
    ('ZT', '专科提前批'),
)


class ACCodeProvinceFilter(CascadingFilter):
    title = '招生省份'
    parameter_name = 'province'
    field = 'province'
    static_choices = PROVINCE_CHOICES


class ACCodeYearFilter(CascadingFilter):
    title = '招生年份'
    parameter_name = 'admission_year'
    field = 'admission_year'


class ACCodeExamTypeFilter(CascadingFilter):
    title = '考试类型'
    parameter_name = 'exam_type'
    field = 'exam_type'
    static_choices = AC_EXAM_TYPE_CHOICES


class ACCodeBatchFilter(CascadingFilter):
    """批次为多值存储（'BK,ZK'），按码成员判定，不做等值匹配。"""
    title = '招生批次'
    parameter_name = 'batch'
    field = 'batch'
    static_choices = AC_BATCH_CHOICES

    def lookups(self, request, model_admin):
        present = set()
        values = self._other_filters_qs(request, model_admin).values_list('batch', flat=True).distinct()
        for value in values:
            present.update(split_batches(value))
        return [(code, label) for code, label in AC_BATCH_CHOICES if code in present]

    def queryset(self, request, queryset):
        value = (self.value() or '').strip().upper()
        if not value:
            return queryset
        return queryset.filter(batch__regex=r'(^|,)%s(,|$)' % value)


class ACUniversitySchoolNatureFilter(CascadingFilter):
    title = '办学性质'
    parameter_name = 'school_nature'
    field = 'university__school_nature'
    static_choices = SCHOOL_NATURE_CHOICES


class ACUniversityEducationLevelFilter(CascadingFilter):
    title = '办学层次'
    parameter_name = 'education_level'
    field = 'university__education_level'
    static_choices = SCHOOL_EDUCATION_LEVEL_CHOICES


class ACUniversityRegionFilter(CascadingFilter):
    title = '所在地区'
    parameter_name = 'region'
    field = 'university__region'
    gbk_sort = True


class ACUniversityRegionTypeFilter(CascadingFilter):
    title = '地区类型'
    parameter_name = 'region_type'
    field = 'university__region_type'
    static_choices = REGION_TYPE_CHOICES


class ACUniversityCityTypeFilter(CascadingFilter):
    title = '城市类型'
    parameter_name = 'city_type'
    field = 'university__city_type'
    static_choices = CITY_TYPE_CHOICES
