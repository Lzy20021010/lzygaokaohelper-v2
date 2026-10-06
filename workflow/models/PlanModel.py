from django.db import models
from workflow.models import Student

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
            ('AI', 'AI生成方案'),
            ('CS', '高考咨询师方案'),
            ('SD', '考生最终方案'),
        ),
        verbose_name="方案类型"
    )

    content = models.JSONField('方案内容')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    is_final = models.BooleanField('是否为最终版', default=False)