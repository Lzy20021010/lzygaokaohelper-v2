from django.contrib.auth import authenticate
from rest_framework import serializers
from .models import SystemUser

class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150, required=True)
    password = serializers.CharField(required=True, write_only=True)

    def validate(self, attrs):
        username = attrs.get('username')
        password = attrs.get('password')

        if username and password:
            user = authenticate(username=username, password=password)
            if not user:
                raise serializers.ValidationError('用户名或密码错误')

            # 检查用户是否激活
            if not user.is_active:
                raise serializers.ValidationError('用户账户已被禁用')

            # 检查用户是否有访问权限（非咨询师角色需要有staff权限）
            if user.role != 'CS' and not user.is_staff:
                raise serializers.ValidationError('用户没有管理后台访问权限')

            attrs['user'] = user
        else:
            raise serializers.ValidationError('请提供用户名和密码')

        return attrs

class UserDetailSerializer(serializers.ModelSerializer):
    role_display = serializers.CharField(source='get_role_display', read_only=True)
    groups = serializers.SerializerMethodField()

    class Meta:
        model = SystemUser
        fields = [
            'id', 'username', 'first_name', 'last_name', 'email',
            'role', 'role_display', 'gender', 'mobile', 'birthday', 'is_active',
            'is_staff', 'is_superuser', 'last_login', 'hire_date', 'groups'
        ]
        read_only_fields = [
            'id', 'username', 'is_active', 'is_staff', 'is_superuser',
            'last_login', 'role_display', 'role', 'hire_date'
        ]

    def get_groups(self, obj):
        return list(obj.groups.values_list('name', flat=True))

class CounselorSerializer(serializers.ModelSerializer):
    """
    咨询师列表序列化器
    用于前端选择咨询师时展示
    """
    name = serializers.SerializerMethodField()
    title = serializers.CharField(source='get_role_display', read_only=True)

    class Meta:
        model = SystemUser
        fields = ['id', 'name', 'username', 'title', 'mobile', 'email']
        read_only_fields = fields
    
    def get_name(self, obj):
        # 拼接姓和名
        last_name = obj.last_name or ''
        first_name = obj.first_name or ''
        return f"{first_name}{last_name}"