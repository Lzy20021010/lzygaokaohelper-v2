from django.db import models
from django.contrib.auth import get_user_model

User = get_user_model()


class ExamYearParam(models.Model):
    """考情参数（一行一个参数）。审定生效值走 reviewed_value，重算只动 suggested_value。"""

    STATUS_AUTO = 'auto'
    STATUS_NEEDS_MARK = 'needs_mark'
    STATUS_REVIEWED = 'reviewed'
    STATUS_CHOICES = (
        (STATUS_AUTO, '系统算出'),
        (STATUS_NEEDS_MARK, '待人工审定'),
        (STATUS_REVIEWED, '已审定'),
    )

    EXAM_TYPE_CHOICES = (('GK', '高考'), ('VE', '职教高考'))

    exam_type = models.CharField('考试类型', max_length=2, choices=EXAM_TYPE_CHOICES, db_index=True)
    candidate_type = models.CharField('科类', max_length=8, db_index=True)
    admission_year = models.PositiveSmallIntegerField('报考年份', db_index=True)
    param_key = models.CharField('参数键', max_length=40, db_index=True)

    status = models.CharField('状态', max_length=16, choices=STATUS_CHOICES,
                              default=STATUS_AUTO, db_index=True)

    # 两值分列（M-3）：JSONField 承载 int / float / str / None 混合
    suggested_value = models.JSONField('建议值（9a 算出，每次重算覆盖）', null=True, blank=True)
    reviewed_value = models.JSONField('审定值（审定后生效，重算不动）', null=True, blank=True)

    # 来源与算式（9a 输出，供审定人判断）
    source = models.TextField('来源', blank=True, default='')
    formula = models.TextField('算式', blank=True, default='')
    reason = models.TextField('说明/不可用原因', blank=True, default='')
    source_year = models.PositiveSmallIntegerField('顶替来源年', null=True, blank=True)
    fallback = models.BooleanField('是否为参考年顶替值', default=False)
    alt = models.JSONField('候选口径（VE 多口径并列）', null=True, blank=True)
    calc_snapshot = models.JSONField('计算快照', default=dict, blank=True)

    # 审定留痕（review action 写）
    reviewed_by = models.ForeignKey(User, null=True, blank=True,
                                    on_delete=models.SET_NULL,
                                    related_name='reviewed_exam_params',
                                    verbose_name='审定人')
    reviewed_at = models.DateTimeField('审定时间', null=True, blank=True)
    note = models.TextField('审定理由/口径依据', blank=True, default='')

    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '考情参数'
        verbose_name_plural = '考情参数'
        unique_together = (('exam_type', 'candidate_type', 'admission_year', 'param_key'),)
        ordering = ('exam_type', 'candidate_type', 'admission_year', 'param_key')
        indexes = [
            models.Index(fields=['admission_year', 'status']),
        ]

    def __str__(self):
        return f'{self.exam_type}/{self.candidate_type}/{self.admission_year}/{self.param_key}'

    @property
    def effective_value(self):
        """审定值优先，否则建议值。供 9d 使用（本笔不实现 9d 的调用）。"""
        return self.reviewed_value if self.status == self.STATUS_REVIEWED else self.suggested_value