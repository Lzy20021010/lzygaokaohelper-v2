from rest_framework import permissions
from django.contrib.auth import get_user_model

User = get_user_model()

class AIAnalysisAccessPermission(permissions.BasePermission):
    """
    AI 智能分析模块访问权限控制
    """
    def has_permission(self, request, view):
        # 检查用户是否已认证
        if not request.user.is_authenticated:
            return False
            
        # 超级管理员拥有所有权限
        if request.user.is_superuser:
            return True
            
        # 检查用户角色
        user_role = getattr(request.user, 'role', None)
        
        # 允许访问的角色
        allowed_roles = ['SA', 'IA', 'CS']
        
        if user_role in allowed_roles:
            return True
            
        # 数据分析师不允许访问
        if user_role == 'AS':
            return False
            
        return False


class IsConsultantOrAdmin(permissions.BasePermission):
    """
    限制访问权限：只有负责的咨询师、管理员或超级管理员可以访问具体对象
    用于检查对特定学生分析数据的访问权限
    """
    def has_object_permission(self, request, view, obj):
        # 超级管理员拥有所有权限
        if request.user.is_superuser:
            return True
            
        # 管理员角色可以访问所有数据
        user_role = getattr(request.user, 'role', None)
        if user_role in ['SA', 'IA']:
            return True
            
        # 咨询师只能访问自己负责的学生相关数据
        if user_role == 'CS':
            return self._check_object_ownership(request.user, obj)
        
        # 其他角色（如 AS）无权限
        return False

    # 检查对象所有权
    def _check_object_ownership(self, user, obj):
        # 直接关联学生的情况（如 AnalysisRequest）
        if hasattr(obj, 'student'):
            if hasattr(obj.student, 'consultant'):
                return obj.student.consultant == user
        
        # 通过其他方式关联学生
        if hasattr(obj, 'consultant'):
            return obj.consultant == user
            
        return False


class CanPerformAnalysis(permissions.BasePermission):
    """
    执行 AI 分析的权限控制
    确保只有授权用户可以执行分析操作
    """
    def has_permission(self, request, view):
        # 基本访问权限检查
        if not request.user.is_authenticated:
            return False
            
        if request.user.is_superuser:
            return True
            
        user_role = getattr(request.user, 'role', None)
        return user_role in ['SA', 'IA', 'CS']
    
    def has_object_permission(self, request, view, obj):
        # 超级管理员拥有所有权限
        if request.user.is_superuser:
            return True
            
        user_role = getattr(request.user, 'role', None)
        
        # 管理员可以自由执行分析
        if user_role in ['SA', 'IA']:
            return True
            
        # 咨询师只能对自己负责的学生执行分析
        if user_role == 'CS':
            return self._check_student_ownership(request.user, obj)
            
        return False

    # 检查学生所有权
    def _check_student_ownership(self, user, obj):
        # 如果对象是学生
        if hasattr(obj, 'consultant'):
            return obj.consultant == user
        # 如果对象关联了学生
        elif hasattr(obj, 'student') and hasattr(obj.student, 'consultant'):
            return obj.student.consultant == user
        return False