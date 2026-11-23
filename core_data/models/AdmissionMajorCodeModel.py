from common.utils.CacheManager import CacheManager
from django.db import models
from django.core.validators import RegexValidator,ValidationError
from core_data.models.AdmissionCodeModel import BATCH_CHOICES
from common.province import province_label
import logging

logger = logging.getLogger(__name__)

class AdmissionMajorCode(models.Model):
    # 招生院校代码
    admission_code = models.ForeignKey(
        'AdmissionCode',
        on_delete=models.CASCADE,
        related_name='major_codes',
        verbose_name="招生院校（项目）代码和名称"
    )

    # 考生类别（动态生成）
    def get_candidate_type_choices(self, admission_code=None):
        # 优先使用传入的 admission_code
        if admission_code:
            exam_type = admission_code.exam_type
            admission_year = admission_code.admission_year
        elif hasattr(self, 'admission_code') and self.admission_code:
            exam_type = self.admission_code.exam_type
            admission_year = self.admission_code.admission_year
        else:
            logger.warning("无法确定考试类型，返回默认选项")
            return [('default', '请选择考试类型')]

        if exam_type == 'GK':
            logger.debug("普通高考考生类别", extra={'exam_type': exam_type})
            return [
                ('WL', '物理组'),
                ('LS', '历史组'),
            ]
        elif exam_type == 'VE':
            if admission_year <= 2026:
                logger.debug("旧版高职分类考试考生类别", extra={'admission_year': admission_year})
                return [
                    ('GS', '面向高中生类'),
                    ('NL', '农林类'),
                    ('XM', '畜牧类'),
                    ('FY', '渔业类'),
                    ('TM', '土木工程类'),
                    ('ZZ', '制造类'),
                    ('DG', '电工类'),
                    ('DZ', '电子类'),
                    ('HG', '化工类'),
                    ('MZ', '纺织类'),
                    ('FZ', '服装类'),
                    ('SP', '食品类'),
                    ('QC', '汽车类'),
                    ('GD', '城市轨道交通类'),
                    ('TD', '铁道运输类'),
                    ('HY', '航运技术管理类'),
                    ('CP', '计算机类'),
                    ('YW', '医药卫生类'),
                    ('XS', '形象设计类'),
                    ('CJ', '财经管理类'),
                    ('SM', '商贸管理类'),
                    ('WG', '物流管理类'),
                    ('LY', '旅游服务类'),
                    ('CY', '餐饮类'),
                    ('MS', '美术与设计类'),
                    ('YY', '音乐与表演类'),
                    ('GB', '广播影视类'),
                    ('TY', '体育类'),
                    ('JY', '教育类'),
                    ('BG', '办公事务类'),
                    ('GG', '公共管理与服务类'),
                ]
            else:
                logger.debug("新版高职分类考试考生类别", extra={'admission_year': admission_year})
                return [
                    ('GS', '面向高中生类'),
                    ('SW', '生物类'),
                    ('TJ', '土建类'),
                    ('HX', '化学类'),
                    ('JX', '机械类'),
                    ('DG', '电工类'),
                    ('MS', '美术类'),
                    ('XX', '信息类'),
                    ('YW', '医卫类'),
                    ('JG', '经管类'),
                    ('JY', '教育类'),
                    ('LY', '旅游类'),
                    ('BY', '表演类'),
                ]
        return []

    # 获取考生类别的显示名称
    def get_candidate_type_display(self):
        try:
            choices = self.get_candidate_type_choices()
            choice_dict = dict(choices)
            return choice_dict.get(self.candidate_type, self.candidate_type)
        except Exception as e:
            logger.error("获取考生类别显示名称失败", extra={'error': str(e), 'candidate_type': self.candidate_type})
            return self.candidate_type

    # 考生类别字段（不直接存储 choices，而是动态计算）
    candidate_type = models.CharField(
        max_length=2,
        verbose_name="考生类别"
    )

    # 招生批次（BE-W22-02：AC 改多值后，专业代码行需自持批次）
    batch = models.CharField(
        max_length=2, choices=BATCH_CHOICES,
        default='', blank=False, verbose_name="招生批次"
    )

    # 招生专业代码（动态验证）
    major_code = models.CharField(
        max_length=3,  # 设置最大长度为3以兼容两种情况
        verbose_name="招生专业代码"
    )

    # 专业名称
    major = models.ForeignKey(
        'MajorCatalog',
        on_delete=models.CASCADE,
        # 允许为空
        null=True,
        blank=True,
        related_name='admission_major_codes',
        verbose_name="招生专业名称"
    )

    # 所属专业组（BE-W21-52：三字段拆分为独立模型）
    major_group = models.ForeignKey(
        'AdmissionMajorGroup',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='admission_major_codes',
        verbose_name="专业组代号"
    )

    #专业方向
    major_direction = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        verbose_name="招生专业方向"
    )

    # 面向（定向）地区
    target_region = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        verbose_name="面向（定向）地区"
    )

    # 动态验证招生专业代码的长度和格式
    def clean(self):
        super().clean()

        # 获取考试类型
        exam_type = getattr(self.admission_code, 'exam_type', None)
        if not exam_type:
            logger.error("招生院校代码未关联，数据完整性检查失败")
            raise ValidationError("招生院校代码未关联，请检查数据完整性。")

        # 构造正则表达式
        if exam_type == 'GK':
            pattern = r'^[0-9A-Z]{3}$'  # 普通高考：3位数字或大写字母
            message = "普通高考的招生专业代码必须为3位数字或大写字母。"
        elif exam_type == 'VE':
            pattern = r'^[0-9A-Z]{2}$'  # 高职分类考试：2位数字或大写字母
            message = "高职分类考试的招生专业代码必须为2位数字或大写字母。"
        else:
            logger.error("未知的考试类型", extra={'exam_type': exam_type})
            raise ValidationError("未知的考试类型，请检查数据。")

        # 验证招生专业代码是否符合规则
        validator = RegexValidator(regex=pattern, message=message)
        validator(self.major_code)

    def __str__(self):
        # 定义考试类型映射关系
        EXAM_TYPE_MAP = {
            'GK': '普通高考',
            'VE': '高职分类考试'
        }
        
        # 安全检查：确保 admission_code 存在
        if not hasattr(self, 'admission_code') or not self.admission_code:
            return f"专业代码 (ID: {self.id if hasattr(self, 'id') else '未保存'})"
        
        # 缓存属性值以避免重复访问
        exam_type_key = self.admission_code.exam_type
        # 使用字典映射简化逻辑，并添加默认处理
        exam_type = EXAM_TYPE_MAP.get(exam_type_key, '未知考试类型')

        # 获取考生类别显示名称
        candidate_type_display = dict(self.get_candidate_type_choices()).get(self.candidate_type, "未知类别")

        # 获取专业名称
        major_name = self.major.major_name if self.major else "未指定专业"

        # 获取面向（定向）地区
        target_region = " - "  + self.target_region if self.target_region else ""

        return (f"[{province_label(self.admission_code.province)} - "
                f"{self.admission_code.admission_year} - {exam_type} - {candidate_type_display}]"
                f"({self.admission_code.project_code}){self.admission_code.project_name} - "
                f"({self.major_code}){major_name}"
                f"{target_region}")
    
    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self._clear_cache()
    
    def delete(self, *args, **kwargs):
        self._clear_cache()
        super().delete(*args, **kwargs)

    # 清除相关缓存
    def _clear_cache(self):
        # 清除按招生代码查询的缓存
        if hasattr(self, 'admission_code_id') and self.admission_code_id:
            cache_key = CacheManager.get_key(
                'core_data',
                'admission_major_code',
                f'admission:{self.admission_code_id}'
            )
            logger.debug("清除按招生代码查询的专业代码缓存", extra={'cache_key': cache_key})
            CacheManager.delete(cache_key)
        
        # 清除候选类型选项缓存
        logger.debug("清除考生类别选项缓存")
        CacheManager.delete_pattern('cd:admissionmajorcode:choices:*')
        
        # 清除过滤器缓存
        logger.debug("清除专业代码过滤器缓存")
        CacheManager.delete_pattern('cd:admission_major_code:filter:*')

    # 按招生代码 ID 获取专业代码列表（带缓存）
    @classmethod
    def get_by_admission_code_cached(cls, admission_code_id: int):
        cache_key = CacheManager.get_key(
            'core_data',
            'admission_major_code',
            f'admission:{admission_code_id}'
        )
        
        # 尝试缓存
        data = CacheManager.get(cache_key)
        if data:
            logger.info("专业代码查询命中缓存", extra={'cache_key': cache_key})
            return data
        
        # 查询数据库
        logger.debug("专业代码查询未命中缓存，查询数据库", extra={'admission_code_id': admission_code_id})
        major_codes = cls.objects.filter(admission_code_id=admission_code_id)
        
        data = [{
            'id': mc.id,
            'candidate_type': mc.candidate_type,
            'candidate_type_display': mc.get_candidate_type_display(),
            'major_code': mc.major_code,
            'major_id': mc.major_id,
            'major_direction': mc.major_direction,
            'target_region': mc.target_region
        } for mc in major_codes]
        
        # 使用模块默认超时时间
        timeout = CacheManager.get_module_timeout('core_data')
        CacheManager.set(cache_key, data, timeout=timeout)
        logger.info("专业代码查询结果已写入缓存", extra={
            'cache_key': cache_key,
            'timeout': timeout,
            'result_count': len(data)
        })
        return data

    class Meta:
        verbose_name = "专业代码"
        verbose_name_plural = "招生院校（项目）专业代码库"
        # 添加自定义权限
        permissions = [
            ("import_admissionmajorcode", "Can import admission major codes")
        ]
        # 添加唯一约束
        constraints = [
            models.UniqueConstraint(
                fields=['admission_code', 'batch', 'candidate_type', 'major_code'],
                name='unique_admission_major_code'
            )
        ]