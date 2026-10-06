from django.core.validators import RegexValidator
from django.db import models
from common.utils.CacheManager import CacheManager
import logging

logger = logging.getLogger(__name__)

class University(models.Model):
    # 学校标识码
    school_code = models.CharField(
        max_length=5,
        validators=[RegexValidator(r'^\d{5}$', '请输入5位数字')],
        verbose_name="学校标识码"
    )

    # 学校名称
    name = models.CharField(max_length=100, verbose_name="学校名称")

    # 办学性质
    SCHOOL_NATURE_CHOICES = [
        ('PU', '公办'),
        ('PR', '民办'),
        ('SF', '中外合作'),
        ('HM', '港澳合作'),
        ('OB', '境外分校'),
    ]
    school_nature = models.CharField(
        max_length=2,
        choices=SCHOOL_NATURE_CHOICES,
        default='PU',
        verbose_name="办学性质"
    )

    # 办学层次
    EDUCATION_LEVEL_CHOICES = [
        ('UG', '本科'),
        ('JC', '专科'),
    ]
    education_level = models.CharField(
        max_length=2,
        choices=EDUCATION_LEVEL_CHOICES,
        default='UG',
        verbose_name="办学层次"
    )

    # 主管部门
    governing_body = models.CharField(max_length=100, verbose_name="主管部门")

    # 所在地区
    region = models.CharField(max_length=50, verbose_name="所在地区")

    # 所在城市
    city = models.CharField(max_length=50, verbose_name="所在城市")

    # 所在地区类型
    REGION_TYPE_CHOICES = [
        ('EA', '东部地区'),
        ('CE', '中部地区'),
        ('WE', '西部地区'),
        ('FC', '福建沿海地区'),
        ('FI', '福建内陆地区'),
    ]
    region_type = models.CharField(
        max_length=2,
        choices=REGION_TYPE_CHOICES,
        default='EA',
        verbose_name="所在地区类型"
    )

    # 所在城市类型
    CITY_TYPE_CHOICES = [
        ('FT', '一线城市'),
        ('NF', '新一线城市'),
        ('ST', '二线城市'),
        ('TT', '三线城市'),
        ('FO', '四线城市'),
        ('FI', '五线城市'),
    ]
    city_type = models.CharField(
        max_length=2,
        choices=CITY_TYPE_CHOICES,
        blank=True,
        null=True,
        verbose_name="所在城市类型"
    )

    def __str__(self):
        return f"{self.name}"

    def save(self, *args, **kwargs):
        # 保存时清除相关缓存
        super().save(*args, **kwargs)
        self._clear_cache()
    
    def delete(self, *args, **kwargs):
        # 删除时清除缓存
        self._clear_cache()
        super().delete(*args, **kwargs)

    # 清除与该校相关的缓存
    def _clear_cache(self):
        # 清除单个学校缓存
        cache_key = CacheManager.get_key('core_data', 'university', self.id)
        logger.debug("清除单个院校缓存", extra={'cache_key': cache_key, 'university_id': self.id})
        CacheManager.delete(cache_key)
        
        # 清除列表缓存
        logger.debug("清除院校列表缓存")
        CacheManager.delete_pattern('cd:university:list:*')
        
        # 清除统计缓存
        logger.debug("清除院校统计缓存")
        CacheManager.delete_pattern('cd:stats:*')
        
        # 清除 API 相关缓存（统一接口使用的缓存）
        logger.debug("清除API相关缓存")
        CacheManager.delete_pattern('cd:api:university:*')
        
        # 清除过滤器缓存
        logger.debug("清除院校过滤器缓存")
        CacheManager.delete_pattern('cd:university:filter:*')

    # 从缓存获取学校数据
    @classmethod
    def get_cached(cls, university_id: int):
        cache_key = CacheManager.get_key('core_data', 'university', university_id)
        
        # 尝试从缓存获取
        data = CacheManager.get(cache_key)
        if data:
            logger.info("院校信息查询命中缓存", extra={'cache_key': cache_key})
            return data
        
        # 从数据库获取并缓存
        logger.debug("院校信息查询未命中缓存，查询数据库", extra={'university_id': university_id})
        try:
            university = cls.objects.get(pk=university_id)
            data = {
                'id': university.id,
                'school_code': university.school_code,
                'name': university.name,
                'school_nature': university.school_nature,
                'education_level': university.education_level,
                'governing_body': university.governing_body,
                'region': university.region,
                'city': university.city,
                'region_type': university.region_type,
                'city_type': university.city_type,
            }
            
            # 使用模块默认超时时间
            timeout = CacheManager.get_module_timeout('core_data')
            CacheManager.set(cache_key, data, timeout=timeout)
            logger.info("院校信息已写入缓存", extra={'cache_key': cache_key, 'timeout': timeout})
            return data
        except cls.DoesNotExist:
            logger.warning("查询的院校不存在", extra={'university_id': university_id})
            return None

    # 获取学校列表（带缓存）
    @classmethod
    def get_list_cached(cls, filters: dict = None):
        # 生成缓存键
        filter_str = '_'.join(f"{k}-{v}" for k, v in sorted(filters.items())) if filters else 'all'
        cache_key = CacheManager.get_key('core_data', 'university', f'list:{filter_str}')
        
        # 尝试缓存
        data = CacheManager.get(cache_key)
        if data:
            logger.info("院校列表查询命中缓存", extra={'cache_key': cache_key})
            return data
        
        # 查询数据库
        logger.debug("院校列表查询未命中缓存，查询数据库", extra={'filters': filters})
        queryset = cls.objects.all()
        if filters:
            queryset = queryset.filter(**filters)
        
        data = list(queryset.values(
            'id', 'school_code', 'name', 'school_nature', 
            'education_level', 'region', 'city'
        ))
        
        # 使用模块默认超时时间
        timeout = CacheManager.get_module_timeout('core_data')
        CacheManager.set(cache_key, data, timeout=timeout)
        logger.info("院校列表已写入缓存", extra={
            'cache_key': cache_key,
            'timeout': timeout,
            'result_count': len(data)
        })
        return data

    # 获取所有唯一地区（带缓存）
    @classmethod
    def get_unique_regions_cached(cls):
        cache_key = CacheManager.get_key('core_data', 'university', 'regions:unique')
        
        # 尝试缓存
        regions = CacheManager.get(cache_key)
        if regions:
            logger.info("院校地区查询命中缓存", extra={'cache_key': cache_key})
            return regions
        
        # 查询数据库
        logger.debug("院校地区查询未命中缓存，查询数据库")
        unique_regions = sorted(
            list(set(cls.objects.values_list('region', flat=True))),
            key=lambda x: x.encode('gbk')
        )
        regions = [{'value': r, 'label': r} for r in unique_regions if r]
        
        # 使用模块默认超时时间
        timeout = CacheManager.get_module_timeout('core_data')
        CacheManager.set(cache_key, regions, timeout=timeout)
        logger.info("院校地区已写入缓存", extra={'cache_key': cache_key, 'timeout': timeout, 'count': len(regions)})
        return regions

    # 获取所有唯一办学层次（带缓存）
    @classmethod
    def get_unique_levels_cached(cls):
        cache_key = CacheManager.get_key('core_data', 'university', 'levels:unique')
        
        # 尝试缓存
        levels = CacheManager.get(cache_key)
        if levels:
            logger.info("院校层次查询命中缓存", extra={'cache_key': cache_key})
            return levels
        
        # 查询数据库
        logger.debug("院校层次查询未命中缓存，查询数据库")
        EDUCATION_LEVEL_MAP = {'UG': '本科', 'JC': '专科'}
        db_levels = set(cls.objects.values_list('education_level', flat=True))
        
        unique_levels = []
        for key in EDUCATION_LEVEL_MAP.keys():
            if key in db_levels:
                unique_levels.append({
                    'value': key,
                    'label': EDUCATION_LEVEL_MAP[key]
                })
        
        levels = [l for l in unique_levels if l['value']]
        
        # 使用模块默认超时时间
        timeout = CacheManager.get_module_timeout('core_data')
        CacheManager.set(cache_key, levels, timeout=timeout)
        logger.info("院校层次已写入缓存", extra={'cache_key': cache_key, 'timeout': timeout, 'count': len(levels)})
        return levels

    class Meta:
        verbose_name = "院校数据"
        verbose_name_plural = "院校信息库"
        ordering = ['school_code']
        # 添加自定义权限
        permissions = [
            ("import_university", "Can import universities")
        ]