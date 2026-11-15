from django.db import models, transaction
from workflow.models import Student
from common.utils.CacheManager import CacheManager

class Plan(models.Model):
    # 考生绑定
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name='plans'
    )

    # 方案名称
    name = models.CharField(
        max_length=50,
        verbose_name="方案名称"
    )  # 如“初稿-2025-07-01”

    # 方案类型
    type = models.CharField(
        max_length=2,
        choices=(
            ('CS', '高考咨询师方案'),
            ('SD', '考生最终方案'),
        ),
        verbose_name="方案类型"
    )

    content = models.JSONField('方案内容')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_final = models.BooleanField('是否为最终版', default=False)
    last_exported_at = models.DateTimeField('最后导出时间', null=True, blank=True)

    # 🔴 B4：终稿互斥的 DB 层兜底。
    # is_final 为真时取 student_id，否则 NULL；配合下方唯一约束，
    # 实现「每个考生至多一条 is_final=True」。NULL 不参与唯一性比较，
    # 所以 false 行可以无限多，true 行每考生只能一条。
    final_student_id = models.GeneratedField(
        expression=models.Case(
            models.When(is_final=True, then=models.F('student_id')),
            default=None,
            output_field=models.BigIntegerField(null=True),
        ),
        output_field=models.BigIntegerField(null=True),
        db_persist=True,
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['final_student_id'],
                name='uniq_plan_final_per_student',
            )
        ]

    def save(self, *args, **kwargs):
        """B4：设为终稿时自动把同考生其它终稿置 False（先清后设，唯一约束才不会被自己撞）。

        🔴 坑位：必须判断 update_fields——若调用方只更新 name 之类的字段，
        不能因为内存里 is_final 恰为 True 就误清别的行。
        """

        update_fields = kwargs.get('update_fields')
        enforce = (
            self.is_final
            and self.student_id is not None
            and (update_fields is None or 'is_final' in update_fields)
        )
        if not enforce:
            super().save(*args, **kwargs)
            if self.pk:
                CacheManager.invalidate_report_cache(self.pk, 'plan_save')
            return

        with transaction.atomic():
            (Plan.objects
                 .filter(student_id=self.student_id, is_final=True)
                 .exclude(pk=self.pk)
                 .update(is_final=False))
            super().save(*args, **kwargs)
        # 志愿表内容变化（新增 / 修改 / 回滚 / 重存）后，报告结果缓存立即失效；
        # 放在保存之后取 pk，避免新建时拼出 pNone 污染版本键。
        if self.pk:
            CacheManager.invalidate_report_cache(self.pk, 'plan_save')

class PlanSnapshot(models.Model):
    """A7-IMPL：方案历史快照（原地改语义，Lzy 2026-11-06 定稿）。

    - API 修改 Plan.content 前，旧 content 整体压入快照（reason='edit'）
    - 回滚前把当前 content 压入快照（reason='rollback'），再把所选快照写回
    - 快照只增不改不删（无更新/删除端点）
    """

    REASON_CHOICES = (
        ('edit', '保存修改前自动存档'),
        ('rollback', '回滚前当前内容存档'),
    )

    plan = models.ForeignKey(
        Plan,
        on_delete=models.CASCADE,
        related_name='snapshots',
        verbose_name='所属方案',
    )
    content = models.JSONField('快照内容')
    reason = models.CharField('存档原因', max_length=10, choices=REASON_CHOICES)
    created_at = models.DateTimeField('存档时间', auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        verbose_name = '方案历史快照'
        verbose_name_plural = verbose_name

    def __str__(self):
        return f'#{self.plan_id} 快照@{self.created_at:%Y-%m-%d %H:%M}({self.reason})'
