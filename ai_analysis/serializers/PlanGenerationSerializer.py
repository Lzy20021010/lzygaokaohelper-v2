from rest_framework import serializers
from workflow.models import Student

class PlanGenerationRequestSerializer(serializers.Serializer):
    student_id = serializers.IntegerField(
        required=True,
        help_text="考生 ID"
    )
    risk_preference = serializers.ChoiceField(
        choices=['aggressive', 'balanced', 'conservative'],
        default='balanced',
        help_text="风险偏好：aggressive(冲刺型), balanced(稳健型), conservative(保守型)"
    )
    plan_name = serializers.CharField(
        max_length=50,
        default='AI 推荐方案',
        help_text="方案名称"
    )

    # 验证学生 ID 有效性
    def validate_student_id(self, value):
        try:
            student = Student.objects.get(pk=value)
            
            # 检查成绩是否缺失（所有考生都必须有成绩）
            if not student.score:
                raise serializers.ValidationError("该考生未填写成绩")
            
            # 普通高考考生必须有位次，高职分类考试可以没有位次
            if student.exam_type == 'GK' and not student.rank:
                raise serializers.ValidationError("该考生未填写位次")
                
        except Student.DoesNotExist:
            raise serializers.ValidationError("考生不存在")
        return value

class PlanGenerationResponseSerializer(serializers.Serializer):
    success = serializers.BooleanField(help_text="是否成功")
    message = serializers.CharField(help_text="响应消息")
    data = serializers.DictField(
        required=False,
        help_text="方案数据"
    )

    # 嵌套的方案详情
    student_id = serializers.IntegerField(source='data.student_id', read_only=True)
    student_name = serializers.CharField(source='data.student_name', read_only=True)
    exam_type = serializers.CharField(source='data.exam_type', read_only=True)
    risk_preference = serializers.CharField(source='data.risk_preference', read_only=True)

    optimal_plan = serializers.ListField(
        child=serializers.DictField(),
        source='data.optimal_plan',
        read_only=True,
        help_text="最优方案志愿列表"
    )

    gradient_distribution = serializers.DictField(
        source='data.gradient_distribution',
        read_only=True,
        help_text="梯度分布统计"
    )

    total_slots = serializers.IntegerField(
        source='data.total_slots',
        read_only=True,
        help_text="总志愿数"
    )

    success_rate = serializers.FloatField(
        source='data.success_rate',
        read_only=True,
        help_text="预估成功率"
    )

    generated_at = serializers.DateTimeField(
        source='data.generated_at',
        read_only=True,
        help_text="生成时间"
    )