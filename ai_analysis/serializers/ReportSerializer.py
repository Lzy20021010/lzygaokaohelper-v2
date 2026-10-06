from rest_framework import serializers

class ReportGenerationSerializer(serializers.Serializer):
    """
    报告生成序列化器

    用于 AIGC 生成的志愿方案解读报告
    """
    plan_id = serializers.IntegerField(read_only=True, help_text="方案 ID")
    plan_name = serializers.CharField(read_only=True, help_text="方案名称")
    plan_type = serializers.CharField(read_only=True, help_text="方案类型 (AI/CS/SD)")
    report_type = serializers.CharField(read_only=True, help_text="报告类型 (IN/OP/CO)")

    title = serializers.CharField(read_only=True, help_text="报告标题")
    content = serializers.CharField(read_only=True, help_text="报告正文")
    highlights = serializers.ListField(
        child=serializers.CharField(),
        read_only=True,
        help_text="关键亮点列表"
    )
    suggestions = serializers.ListField(
        child=serializers.CharField(),
        read_only=True,
        help_text="建议事项列表"
    )

    generated_at = serializers.DateTimeField(read_only=True, help_text="生成时间")

    class Meta:
        ref_name = 'ai_analysis_report_generation'


class ReportGenerationRequestSerializer(serializers.Serializer):
    """
    报告生成请求序列化器

    用于验证前端传入的参数
    """
    report_type = serializers.ChoiceField(
        choices=[
            ('IN', '方案解读'),
            ('OP', '优化建议'),
            ('CO', '确认话术'),
        ],
        default='IN',
        required=False,
        help_text="报告类型（两个字母简写）"
    )