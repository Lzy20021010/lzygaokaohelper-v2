from django.db import models
from workflow.models import Student

class AnalysisRequest(models.Model):
    # 绑定考生
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name='analysis_requests',
        verbose_name="考生"
    )

    # 原始需求文本
    raw_text = models.TextField('原始需求文本')

    # 请求类型
    request_type = models.CharField(
        max_length=2,
        choices=[
            ('DM', '需求分析'),
            ('RG', '地域适配'),
            ('PD', '录取预测'),
            ('PA', '方案生成'),
            ('RP', '报告生成'),
        ],
        verbose_name="请求类型"
    )

    # 输入数据
    input_data = models.JSONField('输入数据', default=dict)

    # 结果数据
    result_data = models.JSONField('结果数据', default=dict, blank=True, null=True)

    # 处理状态
    status = models.CharField(
        max_length=2,
        default='PD',
        choices=[
            ('PD', '待处理'),
            ('PS', '处理中'),
            ('CL', '已完成'),
            ('FL', '失败'),
        ],
        verbose_name="状态"
    )

    # 创建时间
    created_at = models.DateTimeField(auto_now_add=True)

    # 完成时间
    completed_at = models.DateTimeField(blank=True, null=True)