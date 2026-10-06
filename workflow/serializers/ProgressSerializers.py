from django.utils import timezone
from rest_framework import serializers
from ..models import ServiceProgress

class ServiceProgressSerializer(serializers.ModelSerializer):
    status_display = serializers.CharField(source='get_status_display', read_only=True)
    final_admission_major_name = serializers.CharField(
        source='final_admission_major.__str__', read_only=True
    )
    student_name = serializers.CharField(source='student.name', read_only=True)
    consultant_name = serializers.CharField(source='student.consultant.username', read_only=True)
    
    class Meta:
        model = ServiceProgress
        fields = '__all__'
        read_only_fields = ['id', 'status_display', 'final_admission_major_name', 
                           'student_name', 'consultant_name']
    
    def validate_history(self, value):
        # 验证历史记录格式
        if value is not None and not isinstance(value, list):
            raise serializers.ValidationError('历史记录必须是列表格式')
        return value or []
    
    def validate_next_step(self, value):
        # 验证下一步计划长度
        if value and len(str(value).strip()) > 1000:
            raise serializers.ValidationError('下一步计划不能超过1000个字符')
        return value
    
    def validate_student(self, value):
        # 验证student字段
        if not value:
            raise serializers.ValidationError('学生信息不能为空')
        return value
    
    def create(self, validated_data):
        # 确保student字段存在且有效
        if 'student' not in validated_data or not validated_data['student']:
            raise serializers.ValidationError({'student': '必须提供有效的学生信息'})
        
        # 创建进度记录时自动设置初始状态
        if 'status' not in validated_data:
            validated_data['status'] = 'IN'  # 默认待咨询状态
            
        return super().create(validated_data)
    
    def update(self, instance, validated_data):
        # 更新时记录状态变更历史
        if 'status' in validated_data and validated_data['status'] != instance.status:
            self._add_status_change_to_history(instance, validated_data['status'])
        
        return super().update(instance, validated_data)
    
    def _add_status_change_to_history(self, instance, new_status):
        # 添加状态变更记录到历史
        history = instance.history or []
        status_display = dict(ServiceProgress._meta.get_field('status').choices).get(new_status, new_status)
        
        history.append({
            'timestamp': timezone.now().isoformat(),
            'action': 'status_change',
            'from_status': instance.status,
            'to_status': new_status,
            'status_display': status_display
        })
        
        instance.history = history