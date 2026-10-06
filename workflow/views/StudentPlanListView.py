from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.exceptions import NotFound
from . import BaseWorkflowView
from ..models import Plan, Student
from ..serializers.PlanSerializers import PlanSerializer
from ..permissions import WorkflowAccessPermission, IsConsultantOrAdmin
import logging

logger = logging.getLogger(__name__)

class StudentPlanListView(BaseWorkflowView, generics.ListCreateAPIView):
    """
    学生志愿方案列表 API
    
    GET /api/students/{id}/plans/ - 获取方案列表
    POST /api/students/{id}/plans/ - 创建方案
    
    权限控制：
    - 超级管理员（SA）、系统管理员（IA）：所有权限
    - 咨询师（CS）：只能访问自己负责的学生
    - 数据分析师（AS）：无权限
    """
    serializer_class = PlanSerializer
    permission_classes = [WorkflowAccessPermission, IsConsultantOrAdmin]

    # 获取方案列表，基于角色过滤
    def get_queryset(self):
        student_pk = self.kwargs['student_pk']
        
        logger.debug("开始获取学生志愿方案查询集", extra={
            'user_id': self.request.user.id if self.request.user.is_authenticated else None,
            'username': getattr(self.request.user, 'username', None),
            'role': getattr(self.request.user, 'role', None),
            'client_ip': self._get_client_ip(self.request),
            'student_id': student_pk
        })
        
        # 先获取学生对象并检查权限
        try:
            student = Student.objects.get(pk=student_pk)
        except Student.DoesNotExist:
            logger.warning("尝试访问不存在的学生", extra={
                'user_id': self.request.user.id,
                'username': getattr(self.request.user, 'username', None),
                'missing_student_id': student_pk
            })
            raise NotFound("学生不存在")
        
        # 权限检查：咨询师只能访问自己负责的学生
        if (getattr(self.request.user, 'role', None) == 'CS' and 
            not self.request.user.is_superuser):
            if student.consultant != self.request.user:
                logger.warning("咨询师尝试访问非负责学生的数据", extra={
                    'user_id': self.request.user.id,
                    'username': getattr(self.request.user, 'username', None),
                    'student_id': student_pk,
                    'student_consultant_id': student.consultant_id
                })
                from rest_framework.exceptions import PermissionDenied
                raise PermissionDenied("您无权访问该学生的数据")
        
        queryset = Plan.objects.filter(student_id=student_pk).select_related('student')
        
        user = self.request.user
        
        # 超级管理员和管理员可以看到所有方案
        if user.is_superuser or getattr(user, 'role', None) in ['SA', 'IA']:
            logger.debug("超级用户或管理员，返回全部相关方案")
            return queryset.order_by('-created_at')
        
        # 咨询师只能看到自己负责学生的方案
        if getattr(user, 'role', None) == 'CS':
            result = queryset.filter(
                student__consultant=user
            ).order_by('-created_at')
            logger.debug("咨询师角色，返回负责学生的方案", extra={'consultant_id': user.id})
            return result
        
        # 其他角色无权限
        logger.debug("未知角色，无权访问方案")
        return queryset.none()
    
    def perform_create(self, serializer):
        """创建方案时自动关联学生并进行权限检查"""
        student_pk = self.kwargs.get('student_pk')
        
        logger.info("开始创建志愿方案", extra={
            'user_id': self.request.user.id if self.request.user.is_authenticated else None,
            'username': getattr(self.request.user, 'username', None),
            'role': getattr(self.request.user, 'role', None),
            'client_ip': self._get_client_ip(self.request),
            'student_id': student_pk,
            'provided_fields': list(serializer.validated_data.keys()) if hasattr(serializer, 'validated_data') else []
        })
        
        # 获取学生对象
        try:
            student = Student.objects.get(pk=student_pk)
        except Student.DoesNotExist:
            logger.warning("尝试为不存在的学生创建方案", extra={
                'user_id': self.request.user.id,
                'username': getattr(self.request.user, 'username', None),
                'missing_student_id': student_pk
            })
            from rest_framework.exceptions import NotFound
            raise NotFound("学生不存在")
        
        # 权限检查：咨询师只能为自己负责的学生创建方案
        if (getattr(self.request.user, 'role', None) == 'CS' and 
            not self.request.user.is_superuser):
            if student.consultant != self.request.user:
                logger.warning("咨询师尝试为非负责学生创建方案", extra={
                    'user_id': self.request.user.id,
                    'username': getattr(self.request.user, 'username', None),
                    'student_id': student_pk,
                    'student_consultant_id': student.consultant_id
                })
                from rest_framework.exceptions import PermissionDenied
                raise PermissionDenied("您只能为自己的学生创建方案")
        
        # 通过 context 传递 student_id 给序列化器
        serializer.save(student=student)
    
    def create(self, request, *args, **kwargs):
        """重写 create 方法以提供统一的响应格式"""
        try:
            # 调用父类的 create 方法
            response = super().create(request, *args, **kwargs)
            # 修改成功响应格式
            if response.status_code == status.HTTP_201_CREATED:
                logger.info("志愿方案创建成功", extra={
                    'plan_id': response.data.get('id'),
                    'student_id': self.kwargs.get('student_pk'),
                    'plan_type': response.data.get('type'),
                    'created_by': request.user.username
                })
                response.data = {
                    'success': True,
                    'message': '方案创建成功',
                    'data': response.data
                }
            return response
        except Exception as e:
            # 处理异常
            from rest_framework.exceptions import APIException
            if isinstance(e, APIException):
                logger.warning("创建志愿方案时发生API异常", extra={
                    'user_id': request.user.id,
                    'username': getattr(request.user, 'username', None),
                    'error_detail': str(e.detail),
                    'status_code': e.status_code
                })
                return Response({
                    'success': False,
                    'message': str(e.detail)
                }, status=e.status_code)
            else:
                logger.error("创建志愿方案时发生未预期错误", extra={
                    'user_id': request.user.id,
                    'username': getattr(request.user, 'username', None),
                    'error_message': str(e)
                })
                return Response({
                    'success': False,
                    'message': f'方案创建失败：{str(e)}'
                }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # 重写list方法，添加额外的统计信息
    def list(self, request, *args, **kwargs):
        logger.info("收到获取志愿方案列表请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'student_id': self.kwargs.get('student_pk')
        })
        
        queryset = self.get_queryset()
        
        # 获取基础列表数据
        serializer = self.get_serializer(queryset, many=True)
        
        # 添加统计信息
        statistics = {
            'total_count': queryset.count(),
            'ai_plan_count': queryset.filter(type='AI').count(),
            'consultant_plan_count': queryset.filter(type='CS').count(),
            'final_plan_count': queryset.filter(is_final=True).count(),
        }
        
        logger.info("成功获取志愿方案列表", extra={
            'student_id': self.kwargs.get('student_pk'),
            'total_count': statistics['total_count'],
            'ai_plan_count': statistics['ai_plan_count'],
            'consultant_plan_count': statistics['consultant_plan_count'],
            'final_plan_count': statistics['final_plan_count']
        })
        
        response_data = {
            'success': True,
            'data': serializer.data,
            'statistics': statistics,
        }
        
        return Response(response_data, status=status.HTTP_200_OK)