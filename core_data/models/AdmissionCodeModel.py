from common.utils.CacheManager import CacheManager
from datetime import datetime
from django.db import models
from django.core.validators import RegexValidator
from django.core.exceptions import ValidationError
from common.province import PROVINCE_CHOICES
import logging

logger = logging.getLogger(__name__)

class AdmissionCode(models.Model):
    # 招生年份
    admission_year = models.PositiveIntegerField(
        validators=[RegexValidator(r'^\d{4}$', message="招生年份必须为4位数字")],
        verbose_name="招生年份",
        default=datetime.now().year
    )

    # 考试类型
    EXAM_TYPE_CHOICES = [
        ('GK', '普通高考'),
        ('VE', '高职分类考试'),
    ]
    exam_type = models.CharField(
        max_length=2,
        choices=EXAM_TYPE_CHOICES,
        default='GK',
        verbose_name="考试类型"
    )

    BATCH_CHOICES = [('BK', '本科批'), ('ZK', '专科批'), ('ZT', '专科提前批')]

    province = models.CharField(
        max_length=2, choices=PROVINCE_CHOICES,
        default='FJ', blank=False, verbose_name="招生省份"
    )

    batch = models.CharField(
        max_length=2, choices=BATCH_CHOICES,
        default='', blank=True, verbose_name="招生批次"
    )

    # 招生院校
    university = models.ForeignKey(
        'University',
        on_delete=models.CASCADE,
        related_name='admission_codes',
        default='1',
        verbose_name="招生院校"
    )

    # 招生项目代码
    project_code = models.CharField(
        max_length=4,
        validators=[RegexValidator(r'^\d{4}$', message="招生院校（项目）代码必须为4位数字")],
        verbose_name="招生院校（项目）代码"
    )

    # 招生项目名称
    project_name = models.CharField(max_length=100, verbose_name="招生院校（项目）名称")

    def __str__(self):
        return f"[{self.admission_year}]({self.project_code}){self.project_name}"

    def clean(self):
        super().clean()
        if (self.exam_type or '').strip() == 'GK' and not (self.batch or '').strip():
            raise ValidationError({'batch': '普通高考（GK）项目必须标注招生批次'})
    
    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self._clear_cache()
    
    def delete(self, *args, **kwargs):
        self._clear_cache()
        super().delete(*args, **kwargs)

    # 清除相关缓存
    def _clear_cache(self):
        # 清除按年份和考试类型查询的缓存
        logger.debug("清除按年份和考试类型查询的缓存", extra={
            'admission_year': getattr(self, 'admission_year', None),
            'exam_type': getattr(self, 'exam_type', None)
        })
        CacheManager.delete_pattern('cd:admissioncode:list:*')
        
        # 清除单个记录缓存
        cache_key = CacheManager.get_key('core_data', 'admission_code', self.id)
        logger.debug("清除单个招生代码缓存", extra={'cache_key': cache_key})
        CacheManager.delete(cache_key)
        
        # 清除过滤器缓存
        logger.debug("清除招生代码过滤器缓存")
        CacheManager.delete_pattern('cd:admission_code:filter:*')

    # 按年份和考试类型获取招生代码（带缓存）
    @classmethod
    def get_by_year_exam_cached(cls, admission_year: int, exam_type: str, province=None):
        # 生成缓存键
        cache_key = CacheManager.get_key(
            'core_data',
            'admission_code',
            f'list:{admission_year}:{exam_type}:{province or "ALL"}'
        )
        
        # 尝试缓存
        data = CacheManager.get(cache_key)
        if data:
            logger.info("招生代码查询命中缓存", extra={'cache_key': cache_key})
            return data
        
        # 查询数据库
        logger.debug("招生代码查询未命中缓存，查询数据库", extra={
            'admission_year': admission_year,
            'exam_type': exam_type
        })
        admission_codes = cls.objects.filter(
            admission_year=admission_year,
            exam_type=exam_type
        )
        if province:
            admission_codes = admission_codes.filter(province=province)
        
        data = [{
            'id': ac.id,
            'project_code': ac.project_code,
            'project_name': ac.project_name,
            'university_id': ac.university_id,
            'province': ac.province,
            'batch': ac.batch
        } for ac in admission_codes]
        
        # 使用模块默认超时时间
        timeout = CacheManager.get_module_timeout('core_data')
        CacheManager.set(cache_key, data, timeout=timeout)
        logger.info("招生代码查询结果已写入缓存", extra={
            'cache_key': cache_key,
            'timeout': timeout,
            'result_count': len(data)
        })
        return data

    class Meta:
        verbose_name = "招生代码"
        verbose_name_plural = "招生院校（项目）代码库"
        ordering = ['project_code']
        # 添加自定义权限
        permissions = [
            ("import_admissioncode", "Can import admission codes")
        ]
        # 添加唯一约束
        constraints = [
            models.UniqueConstraint(
                fields=['admission_year', 'exam_type', 'university', 'project_code', 'province', 'batch'],
                name='unique_admission_code'
            )
        ]