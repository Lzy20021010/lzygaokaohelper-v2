from rest_framework import permissions
from django.contrib.auth import get_user_model

User = get_user_model()

class WorkflowAccessPermission(permissions.BasePermission):
    """
    机构工作流模块访问权限控制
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
    """
    def has_object_permission(self, request, view, obj):
        # 超级管理员拥有所有权限
        if request.user.is_superuser:
            return True
            
        # 管理员角色可以访问所有数据
        if getattr(request.user, 'role', None) in ['SA', 'IA']:
            return True
            
        # 咨询师只能访问自己负责的学生相关数据
        if getattr(request.user, 'role', None) == 'CS':
            # 检查对象是否与当前用户关联
            return self._check_object_ownership(request.user, obj)
            
        return False

    # 检查对象所有权
    def _check_object_ownership(self, user, obj):
        # 直接关联学生的情况
        if hasattr(obj, 'consultant'):
            return obj.consultant == user
        
        # 通过学生关联的情况
        if hasattr(obj, 'student') and hasattr(obj.student, 'consultant'):
            return obj.student.consultant == user
        
        # 处理学生档案的特殊情况
        if hasattr(obj, 'student'):
            return obj.student.consultant == user
            
        return False

class IsOrderAdmin(permissions.BasePermission):
    """
    订单与支付记录：仅超管 / SA / IA（Lzy 2026-11-15 裁定，不对 CS 开放）。

    🔴 必须同时实现 has_permission：
       `list` / `create` 走的是视图级校验，只写 has_object_permission 等于完全不拦
       —— 这正是改造前 CS 能列出订单、也能进入详情页的原因。
    """
    message = '订单功能仅对管理员开放'

    def has_permission(self, request, view):
        user = getattr(request, 'user', None)
        if user is None or not user.is_authenticated:
            return False
        if user.is_superuser:
            return True
        return getattr(user, 'role', None) in ('SA', 'IA')

    def has_object_permission(self, request, view, obj):
        return self.has_permission(request, view)

class CanAssignConsultant(permissions.BasePermission):
    """
    咨询师指派权限控制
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
        
        # 管理员可以自由指派
        if user_role in ['SA', 'IA']:
            return True
            
        # 咨询师只能操作自己负责的学生
        if user_role == 'CS':
            return self._check_student_ownership(request.user, obj)
            
        return False

    # 检查学生所有权
    def _check_student_ownership(self, user, obj):
        if hasattr(obj, 'consultant'):
            return obj.consultant == user
        elif hasattr(obj, 'student') and hasattr(obj.student, 'consultant'):
            return obj.student.consultant == user
        return False
