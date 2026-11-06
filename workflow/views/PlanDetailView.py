from rest_framework import generics, status
from rest_framework.response import Response
from . import BaseWorkflowView
from ..models import Plan, PlanSnapshot
from ..serializers.PlanSerializers import PlanDetailSerializer
from ..permissions import WorkflowAccessPermission, IsConsultantOrAdmin
import logging
from django.db import IntegrityError, transaction

logger = logging.getLogger(__name__)

class PlanDetailView(BaseWorkflowView, generics.RetrieveUpdateDestroyAPIView):
    """
    志愿方案详情 API
    
    GET /api/plans/{id}/ - 方案详情
    PUT /api/plans/{id}/ - 更新方案
    PATCH /api/plans/{id}/ - 部分更新方案
    DELETE /api/plans/{id}/ - 删除方案
    
    权限控制：
    - 超级管理员（SA）、系统管理员（IA）：所有权限
    - 咨询师（CS）：只能访问自己负责学生的方案
    - 数据分析师（AS）：无权限
    """
    serializer_class = PlanDetailSerializer
    permission_classes = [WorkflowAccessPermission, IsConsultantOrAdmin]

    # 获取方案详情，基于角色过滤
    def get_queryset(self):
        user = self.request.user
        
        logger.debug("开始获取志愿方案查询集", extra={
            'user_id': user.id,
            'username': getattr(user, 'username', None),
            'role': getattr(user, 'role', None)
        })
        
        queryset = Plan.objects.select_related('student').all()
        
        # 超级管理员和管理员可以看到所有方案
        if user.is_superuser or getattr(user, 'role', None) in ['SA', 'IA']:
            logger.debug("超级用户或管理员，返回全部方案")
            return queryset
        
        # 咨询师只能看到自己负责学生相关的方案
        if getattr(user, 'role', None) == 'CS':
            result = queryset.filter(student__consultant=user)
            logger.debug("咨询师角色，仅返回负责学生的方案", extra={'consultant_id': user.id})
            return result
        
        # 其他角色无权限
        logger.debug("未知角色，无权访问方案")
        return queryset.none()

    # 重写 get_object 方法，添加权限检查
    def get_object(self):
        logger.debug("开始获取指定ID的志愿方案", extra={
            'requesting_user_id': self.request.user.id,
            'plan_id': self.kwargs['pk']
        })
        
        # 先使用未过滤的查询集获取对象
        queryset = Plan.objects.select_related('student').all()
        
        # 获取对象
        try:
            instance = queryset.get(pk=self.kwargs['pk'])
        except Plan.DoesNotExist:
            logger.warning("请求的志愿方案不存在", extra={'plan_id': self.kwargs['pk']})
            from rest_framework.exceptions import NotFound
            raise NotFound("方案不存在")
        
        # 对于咨询师，额外检查学生归属
        if (getattr(self.request.user, 'role', None) == 'CS' and 
            not self.request.user.is_superuser):
            if instance.student.consultant != self.request.user:
                logger.warning("咨询师尝试访问非负责学生的方案", extra={
                    'user_id': self.request.user.id,
                    'student_id': instance.student.id,
                    'expected_consultant': getattr(instance.student.consultant, 'id', None)
                })
                from rest_framework.exceptions import PermissionDenied
                raise PermissionDenied("您无权访问该方案")
        
        logger.info("成功获取志愿方案", extra={
            'plan_id': instance.id,
            'plan_name': instance.name,
            'student_id': instance.student.id,
            'student_name': instance.student.name
        })
        return instance

    # 获取方案详情
    def retrieve(self, request, *args, **kwargs):
        logger.info("收到获取志愿方案详情请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'plan_id': kwargs.get('pk')
        })

        instance = self.get_object()
        serializer = self.get_serializer(instance)
        
        logger.info("成功返回志愿方案详情", extra={
            'plan_id': instance.id,
            'student_id': instance.student.id
        })
        
        return Response({
            'success': True,
            'data': serializer.data
        }, status=status.HTTP_200_OK)

    # 更新方案（完全更新）
    def update(self, request, *args, **kwargs):
        logger.info("收到更新志愿方案请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'plan_id': kwargs.get('pk'),
            'update_type': 'partial' if kwargs.get('partial') else 'full'
        })

        partial = kwargs.pop('partial', False)
        instance = self.get_object()
        # A7-IMPL 口径③：AI 方案 content 只读（is_final/name 仍可改）
        if instance.type == 'AI' and 'content' in request.data:
            return Response({
                'success': False,
                'message': 'AI 方案只读，请先「复制为 CS 方案」后再修改',
            }, status=status.HTTP_400_BAD_REQUEST)
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        
        if serializer.is_valid():
            try:
                self.perform_update(serializer)
            except IntegrityError:
                # B4：并发下两个请求同时置终稿，唯一索引会拦住后到的那个。
                # 走到这里说明另一个请求已抢先成功，返回 409 让前端刷新。
                logger.warning("终稿互斥冲突，另一请求已抢先设为最终版", extra={
                    'plan_id': instance.id,
                    'student_id': instance.student.id,
                })
                return Response({
                    'success': False,
                    'message': '该考生已有其他方案被设为最终版，请刷新后重试',
                }, status=status.HTTP_409_CONFLICT)
            
            logger.info("志愿方案更新成功", extra={
                'plan_id': instance.id,
                'plan_name': instance.name,
                'student_id': instance.student.id,
                'updated_fields': list(request.data.keys())
            })
            return Response({
                'success': True,
                'message': '方案更新成功',
                'data': serializer.data
            }, status=status.HTTP_200_OK)
        else:
            logger.warning("志愿方案数据验证失败", extra={
                'plan_id': kwargs.get('pk'),
                'errors': serializer.errors,
                'submitted_data': request.data
            })
            return Response({
                'success': False,
                'message': '方案更新失败',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

    def perform_update(self, serializer):
        """A7-IMPL：content 有实质变更时，先把旧 content 压入 PlanSnapshot（reason='edit'）。"""
        old_content = serializer.instance.content
        new_content = serializer.validated_data.get('content')
        with transaction.atomic():
            if new_content is not None and new_content != old_content:
                PlanSnapshot.objects.create(
                    plan=serializer.instance, content=old_content, reason='edit')
            super().perform_update(serializer)

    # 删除方案
    def destroy(self, request, *args, **kwargs):
        logger.info("收到删除志愿方案请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'plan_id': kwargs.get('pk')
        })

        instance = self.get_object()
        plan_name = instance.name
        
        logger.debug("准备删除志愿方案", extra={
            'plan_id': instance.id,
            'plan_name': plan_name,
            'student_id': instance.student.id
        })
        
        self.perform_destroy(instance)
        
        logger.info("志愿方案删除成功", extra={
            'plan_id': instance.id,
            'plan_name': plan_name,
            'student_id': instance.student.id
        })
        
        return Response({
            'success': True,
            'message': f'方案 "{plan_name}" 删除成功'
        }, status=status.HTTP_200_OK)
