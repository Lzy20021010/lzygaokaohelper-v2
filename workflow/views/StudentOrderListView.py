from rest_framework import generics, status
from rest_framework.response import Response
from . import BaseWorkflowView
from ..models import ServiceOrder, Student
from ..serializers.OrderSerializers import ServiceOrderSerializer
from ..permissions import WorkflowAccessPermission, IsConsultantOrAdmin
import logging

logger = logging.getLogger(__name__)

class StudentOrderListView(BaseWorkflowView, generics.ListCreateAPIView):
    """
    GET /api/students/{id}/orders/ - 订单列表
    POST /api/students/{id}/orders/ - 添加订单
    """
    serializer_class = ServiceOrderSerializer
    permission_classes = [WorkflowAccessPermission, IsConsultantOrAdmin]
    
    def get_queryset(self):
        student_pk = self.kwargs['student_pk']
        queryset = ServiceOrder.objects.filter(student_id=student_pk)
        
        user = self.request.user
        # 超级管理员和管理员可以看到所有订单
        if user.is_superuser or getattr(user, 'role', None) in ['SA', 'IA']:
            return queryset
            
        # 咨询师只能看到自己负责学生相关的订单
        if getattr(user, 'role', None) == 'CS':
            return queryset.filter(student__consultant=user)
            
        return queryset.none()
    
    def list(self, request, *args, **kwargs):
        student_pk = self.kwargs['student_pk']
        
        logger.info("收到获取订单列表请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'student_id': student_pk
        })
        
        # 使用缓存方法获取数据
        orders = ServiceOrder.get_list_by_student_cached(student_pk, user=request.user)
        
        logger.info("成功获取订单列表", extra={
            'student_id': student_pk,
            'order_count': len(orders),
            'from_cache': True
        })
        
        return Response({
            'success': True,
            'data': orders,
            'count': len(orders)
        })
    
    def create(self, request, student_pk):
        logger.info("收到创建订单请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'student_id': student_pk,
            'provided_fields': list(request.data.keys())
        })
        
        # 确保订单关联到正确的学生
        request.data['student'] = student_pk
        
        # 咨询师只能为自己负责的学生创建订单
        if (getattr(request.user, 'role', None) == 'CS' and 
            not request.user.is_superuser):
            try:
                student = Student.objects.get(pk=student_pk)
                if student.consultant != request.user:
                    logger.warning("咨询师尝试为非负责学生创建订单", extra={
                        'user_id': request.user.id,
                        'username': getattr(request.user, 'username', None),
                        'student_id': student_pk,
                        'student_consultant_id': student.consultant_id
                    })
                    return Response({
                        'success': False,
                        'message': '您只能为自己的学生创建订单'
                    }, status=status.HTTP_403_FORBIDDEN)
            except Student.DoesNotExist:
                logger.warning("尝试为不存在的学生创建订单", extra={
                    'user_id': request.user.id,
                    'username': getattr(request.user, 'username', None),
                    'missing_student_id': student_pk
                })
                return Response({
                    'success': False,
                    'message': '学生不存在'
                }, status=status.HTTP_404_NOT_FOUND)
        
        serializer = self.get_serializer(data=request.data)
        if serializer.is_valid():
            order = serializer.save()
            logger.info("订单创建成功", extra={
                'order_id': order.id,
                'student_id': student_pk,
                'service_type': order.service_type,
                'total_amount': order.total_amount,
                'created_by': request.user.username
            })
            return Response({
                'success': True,
                'message': '订单创建成功',
                'data': serializer.data
            }, status=status.HTTP_201_CREATED)
        else:
            logger.warning("订单创建失败", extra={
                'user_id': request.user.id,
                'username': getattr(request.user, 'username', None),
                'student_id': student_pk,
                'errors': serializer.errors,
                'submitted_data': request.data
            })
            return Response({
                'success': False,
                'message': '订单创建失败',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)