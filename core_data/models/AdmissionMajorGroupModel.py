import re

from common.utils.CacheManager import CacheManager
from core_data.models.AdmissionCodeModel import split_batches
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.db import models
import logging

logger = logging.getLogger(__name__)

# 再选科目（BE-W22-02）：多选、必填，存储为按固定序的中文标签逗号串
RESELECT_SUBJECT_CHOICES = (('化学', '化学'), ('生物', '生物'), ('政治', '政治'), ('地理', '地理'))
RESELECT_SUBJECT_ORDER = ('化学', '生物', '政治', '地理')


def split_subjects(value):
    """'化学,生物' / '化学、生物' / ['生物', '化学'] → ['化学', '生物']（固定序在前）。"""
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        parts = [str(v) for v in value]
    else:
        parts = [p for p in re.split(r'[,，、/\s]+', str(value)) if p]
    picked = []
    for part in parts:
        token = part.strip()
        if token and token not in picked:
            picked.append(token)
    head = [s for s in RESELECT_SUBJECT_ORDER if s in picked]
    tail = [s for s in picked if s not in RESELECT_SUBJECT_ORDER]
    return head + tail


def normalize_subjects(value):
    return ','.join(split_subjects(value))


class AdmissionMajorGroup(models.Model):
    """专业组（BE-W21-52：由 AdmissionMajorCode 三字段拆出单设模型）。"""

    # 招生院校代码（BE-W23-03：候选限普通高考且含本科批）
    admission_code = models.ForeignKey(
        'AdmissionCode',
        on_delete=models.CASCADE,
        related_name='major_groups',
        verbose_name="招生院校（项目）代码和名称",
        limit_choices_to={'exam_type': 'GK', 'batch__contains': 'BK'},
    )

    CANDIDATE_TYPE_CHOICES = [('WL', '物理组'), ('LS', '历史组')]

    # 考生类别（BE-W22-02：专业组按考生类别区分，同类别的组代号会重复）
    candidate_type = models.CharField(
        max_length=2, choices=CANDIDATE_TYPE_CHOICES, default='',
        blank=False, verbose_name="考生类别"
    )

    # 专业组代号
    group_code = models.CharField(max_length=10, verbose_name="专业组代号")

    # 再选科目
    subject_requirement = models.CharField(
        max_length=20, blank=False, default='', verbose_name="再选科目"
    )

    # 专业组备注
    group_remark = models.CharField(
        max_length=100, blank=True, default='', verbose_name="专业组备注"
    )

    def __str__(self):
        return f"{self.admission_code} - {self.group_code}"

    def clean(self):
        super().clean()
        admission_code = getattr(self, 'admission_code', None)
        if admission_code is None:
            raise ValidationError({'admission_code': '请选择招生院校（项目）代码和名称'})
        if (admission_code.exam_type or '').strip() != 'GK':
            raise ValidationError({'admission_code': '专业组只在普通高考（GK）项目下设置'})
        if 'BK' not in split_batches(admission_code.batch):
            raise ValidationError({'admission_code': '专业组只在本科批项目下设置'})

        province = (admission_code.province or '').strip()
        if province == 'FJ':
            pattern, message = r'^\d{3}$', '福建省的专业组代号必须为 3 位数字'
        elif province == 'JS':
            pattern, message = r'^\d{2}$', '江苏省的专业组代号必须为 2 位数字'
        else:
            raise ValidationError({'group_code': '未知招生省份，无法校验专业组代号格式'})
        RegexValidator(regex=pattern, message=message)((self.group_code or '').strip())

        if not (self.candidate_type or '').strip():
            raise ValidationError({'candidate_type': '考生类别不能为空'})

        subjects = split_subjects(self.subject_requirement)
        if not subjects:
            raise ValidationError({'subject_requirement': '再选科目不能为空'})
        illegal = [s for s in subjects if s not in RESELECT_SUBJECT_ORDER]
        if illegal:
            raise ValidationError({'subject_requirement': '再选科目取值非法：%s' % '、'.join(illegal)})
        if len(subjects) != 2:
            raise ValidationError({'subject_requirement': '再选科目必须恰好选择两项'})
        self.subject_requirement = ','.join(subjects)

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self._clear_cache()

    def delete(self, *args, **kwargs):
        self._clear_cache()
        super().delete(*args, **kwargs)

    def _clear_cache(self):
        logger.debug("清除专业组变更后的专业代码与招生代码过滤缓存")
        CacheManager.delete_pattern('cd:admissionmajorcode:*')
        CacheManager.delete_pattern('cd:admission_code:filter:*')

    class Meta:
        verbose_name = "专业组"
        verbose_name_plural = "招生院校（项目）专业组库"
        ordering = ['admission_code', 'group_code']
        permissions = [
            ("import_admissionmajorgroup", "Can import admission major groups")
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['admission_code', 'candidate_type', 'group_code'],
                name='unique_admission_major_group'
            )
        ]
