from django.db import models
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator

from common.province import PROVINCE_CHOICES, jiangsu_violation, province_label


class ScoreRankTable(models.Model):
    """
    一分一段表（位次<->分数换算）。数据来源＝WPS 知识库（G-5），由 import_score_rank 导入。

    业务约束（M3-8）：
    - BC-1：福建高职分类考试（VE）官方不提供一分一段表，本表本次仅含 GK（物理/历史组）。
    - CF-1：VE 民间位次数据系统内全禁，不得导入本表。
    - R16：无外键、无隐式默认外键。
    """
    PROVINCE_DEFAULT = 'FJ'
    # M4-3-OC-8（Lzy 2026-10-24 v2 裁决）：批次线**不落 settings、不落常量**，改在本表加字段标记。
    # ⇒ 批次线与该年一分一段表【同源同表】：分数＝该行 score，位次＝该行 cumulative，不存在第二份数据源。
    BATCH_LINE_NONE = 'NB'
    BATCH_LINE_CHOICES = [
        (BATCH_LINE_NONE, '非批次线'),
        ('BK', '本科批控制线'),
        ('ZK', '专科批控制线'),
    ]
    EXAM_TYPE_CHOICES = [('GK', '普通高考'), ('VE', '高职分类考试')]
    CANDIDATE_TYPE_CHOICES = [('WL', '物理组'), ('LS', '历史组')]

    province = models.CharField(max_length=2, choices=PROVINCE_CHOICES, default='FJ', verbose_name="招生省份")
    admission_year = models.PositiveIntegerField(
        validators=[RegexValidator(r'^\d{4}$', message="招生年份必须为4位数字")],
        verbose_name="招生年份",
    )
    exam_type = models.CharField(max_length=10, choices=EXAM_TYPE_CHOICES, verbose_name="考试类型")
    candidate_type = models.CharField(max_length=20, choices=CANDIDATE_TYPE_CHOICES, verbose_name="考生类别")
    score = models.IntegerField(verbose_name="分数")
    count = models.IntegerField(verbose_name="本分数段人数")
    cumulative = models.IntegerField(verbose_name="累计人数")
    batch_line = models.CharField(
        max_length=10, default=BATCH_LINE_NONE, choices=BATCH_LINE_CHOICES,
        verbose_name="批次线标记",
    )
    remark = models.CharField(max_length=200, blank=True, default='', verbose_name="备注")

    class Meta:
        verbose_name = "一分一段表"
        verbose_name_plural = "一分一段表"
        constraints = [
            models.UniqueConstraint(
                fields=['province', 'exam_type', 'candidate_type', 'admission_year', 'score'],
                name='unique_score_rank_row',
            ),
        ]
        indexes = [
            models.Index(fields=['exam_type', 'candidate_type', 'admission_year'], name='idx_srt_group'),
            models.Index(fields=['exam_type', 'candidate_type', 'admission_year', 'score'], name='idx_srt_group_score'),
        ]

    def clean(self):
        super().clean()
        msg = jiangsu_violation(self.province, self.exam_type)
        if msg:
            raise ValidationError({'exam_type': msg})

    def __str__(self):
        return (f"[{self.admission_year} - {province_label(self.province)} - "
                f"{self.get_exam_type_display()} - {self.get_candidate_type_display()}]{self.score}分")
