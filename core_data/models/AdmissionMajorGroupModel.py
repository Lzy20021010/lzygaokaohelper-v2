import re

from common.utils.CacheManager import CacheManager
from core_data.models.AdmissionCodeModel import split_batches
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from common.province import province_label
from django.db import models
import logging

logger = logging.getLogger(__name__)

# 再选科目（BE-W24-01）：存储缩略名（口径同考生信息模型），显示中文；空串表示不限选考科目
SUBJECT_CODE = {'化学': 'CH', '生物': 'BI', '政治': 'PO', '地理': 'GE'}
SUBJECT_LABEL = {'CH': '化学', 'BI': '生物', 'PO': '政治', 'GE': '地理'}
RESELECT_SUBJECT_CHOICES = (('CH', '化学'), ('BI', '生物'), ('PO', '政治'), ('GE', '地理'))
RESELECT_SUBJECT_ORDER = ('CH', 'BI', 'PO', 'GE')
# 福建专业组代号 → 再选科目（缩略名串；空串＝不限选考科目）
FJ_GROUP_SUBJECTS = {
    '500': 'CH', '516': 'CH,BI', '600': 'BI', '619': 'BI,GE',
    '700': 'PO', '719': 'PO,GE', '900': 'GE', '999': '',
}


def raw_subject_tokens(value):
    """把中文逗号/顿号/斜杠/空白分隔的输入拆成原始 token（不做合法性判断）。"""
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [p for p in re.split(r'[,，、/\s]+', str(value)) if p]


def split_subjects(value):
    """中文或缩略名混合输入 → 按固定序的缩略名列表（去空、去重、丢弃非法值）。

    同时接受 '化学,生物' / 'CH,BI' / 'ch、bi' / ['CH','BI']。
    """
    picked = []
    for token in raw_subject_tokens(value):
        code = SUBJECT_CODE.get(token, token.upper())
        if code in SUBJECT_LABEL and code not in picked:
            picked.append(code)
    return [code for code in RESELECT_SUBJECT_ORDER if code in picked]


def normalize_subjects(value):
    return ','.join(split_subjects(value))


def subject_display(value):
    """缩略名串 → 中文顿号显示（如 'CH,BI' → '化学、生物'）；空 → ''。"""
    return '、'.join(SUBJECT_LABEL[code] for code in split_subjects(value))


def subjects_from_fujian_group_code(province, group_code):
    """福建专业组代号自动识别再选科目；非福建或未命中返回 None。"""
    if (province or '').strip().upper() != 'FJ':
        return None
    return FJ_GROUP_SUBJECTS.get(str(group_code or '').strip())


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
        max_length=20, blank=True, default='', verbose_name="再选科目"
    )

    # 专业组备注
    group_remark = models.CharField(
        max_length=100, blank=True, default='', verbose_name="专业组备注"
    )

    def __str__(self):
        ac = self.admission_code
        exam = {'GK': '普通高考', 'VE': '高职分类考试'}.get(ac.exam_type, ac.get_exam_type_display())
        cand = dict(self.CANDIDATE_TYPE_CHOICES).get(self.candidate_type, self.candidate_type)
        return (f"[{province_label(ac.province)} - {ac.admission_year} - {exam} - {cand}]"
                f"({ac.project_code}){ac.project_name} - {self.group_code}")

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

        tokens = raw_subject_tokens(self.subject_requirement)
        illegal = [t for t in tokens if t not in SUBJECT_CODE and t.upper() not in SUBJECT_LABEL]
        if illegal:
            raise ValidationError({'subject_requirement': '再选科目取值非法：%s' % '、'.join(illegal)})
        subjects = split_subjects(self.subject_requirement)
        auto = subjects_from_fujian_group_code(province, self.group_code)
        if auto is not None:
            subjects = split_subjects(auto)
        if len(subjects) > 2:
            raise ValidationError({'subject_requirement': '再选科目最多选择两项'})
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
