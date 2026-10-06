from rest_framework import serializers
from ..models import Plan

class PlanSerializer(serializers.ModelSerializer):
    """
    志愿方案序列化器
    
    功能：
    1. 基础字段序列化
    2. AI 生成方案的智能解析（提取摘要信息）
    3. 方案类型和考生信息的展示
    """
    # 只读字段：从模型方法或关联对象获取
    type_display = serializers.CharField(source='get_type_display', read_only=True)
    student_name = serializers.CharField(source='student.name', read_only=True)
    
    # AI 方案解析字段（动态提取 content 中的关键信息）
    optimal_plan_summary = serializers.SerializerMethodField(
        help_text="最优方案摘要（前 5 个志愿）"
    )
    gradient_distribution = serializers.SerializerMethodField(
        help_text="梯度分布统计"
    )
    success_rate = serializers.FloatField(
        source='content.success_rate',
        read_only=True,
        help_text="预估成功率"
    )
    total_slots = serializers.IntegerField(
        source='content.total_slots',
        read_only=True,
        help_text="总志愿数"
    )
    generated_at = serializers.DateTimeField(
        source='content.generated_at',
        read_only=True,
        allow_null=True,
        help_text="生成时间"
    )

    # 提取最优方案的前5个志愿
    def get_optimal_plan_summary(self, obj):
        if isinstance(obj.content, dict) and 'optimal_plan' in obj.content:
            optimal_plan = obj.content['optimal_plan']
            # 返回前5个志愿的简化信息
            return [
                {
                    'volunteer_index': v.get('volunteer_index'),
                    'university_name': v.get('university_name'),
                    'major_name': v.get('major_name'),
                    'gradient_label': v.get('gradient_label'),
                    'probability': v.get('probability'),
                }
                for v in optimal_plan[:5]
            ]
        return None

    # 提取梯度分布统计
    def get_gradient_distribution(self, obj):
        if isinstance(obj.content, dict) and 'gradient_distribution' in obj.content:
            return obj.content['gradient_distribution']
        return None

    # 创建方案时自动关联学生
    def create(self, validated_data):
        # 从 context 获取 student（如果 perform_create 没有设置）
        if 'student' not in validated_data:
            student_id = self.context.get('student_id')
            if student_id:
                from ..models import Student
                validated_data['student'] = Student.objects.get(pk=student_id)
        return super().create(validated_data)
    
    class Meta:
        model = Plan
        fields = [
            # 基础字段
            'id',
            'student',
            'student_name',
            'name',
            'type',
            'type_display',
            'content',
            'is_final',
            'created_at',
            'updated_at',
            
            # AI 方案特有字段
            'optimal_plan_summary',
            'gradient_distribution',
            'success_rate',
            'total_slots',
            'generated_at',
        ]
        read_only_fields = [
            'id',
            'student',
            'created_at',
            'updated_at',
            'type_display',
            'student_name',
            'optimal_plan_summary',
            'gradient_distribution',
            'success_rate',
            'total_slots',
            'generated_at',
        ]