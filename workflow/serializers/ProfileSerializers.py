from rest_framework import serializers
from ..models import StudentProfile

class StudentProfileSerializer(serializers.ModelSerializer):
    student_name = serializers.CharField(source='student.name', read_only=True)
    consultant_name = serializers.CharField(source='student.consultant.username', read_only=True)
    exam_type_display = serializers.CharField(source='student.get_exam_type_display', read_only=True)
    candidate_type_display = serializers.SerializerMethodField()
    
    class Meta:
        model = StudentProfile
        fields = '__all__'
        read_only_fields = ['id', 'created_at', 'student_name', 
                           'consultant_name', 'exam_type_display', 'candidate_type_display']
        extra_kwargs = {
            'student': {'required': False}
        }

    # 获取考生类别的显示名称
    def get_candidate_type_display(self, obj):
        return obj.student.get_candidate_type_display()

    # 验证原始需求文本
    def validate_raw_demand(self, value):
        if value is not None and len(str(value).strip()) < 5:
            raise serializers.ValidationError('原始需求文本至少需要5个字符')
        return value

    # 验证量化偏好数据
    def validate_preferences(self, value):
        if value is not None and not isinstance(value, dict):
            raise serializers.ValidationError('量化偏好必须是字典格式')
        return value or {}

    # 验证地域推荐结果
    def validate_geo_recommendations(self, value):
        if value is not None and not isinstance(value, dict):
            raise serializers.ValidationError('地域推荐结果必须是字典格式')
        return value or {}

    # 验证咨询备注
    def validate_notes(self, value):
        if value is not None and len(str(value).strip()) > 1000:
            raise serializers.ValidationError('咨询备注不能超过1000个字符')
        return value

    def create(self, validated_data):
        # 创建时student是必需的
        if 'student' not in validated_data:
            raise serializers.ValidationError({'student': '学生信息不能为空'})
        return super().create(validated_data)

    def update(self, instance, validated_data):
        # 更新时移除student字段的验证
        validated_data.pop('student', None)
        return super().update(instance, validated_data)