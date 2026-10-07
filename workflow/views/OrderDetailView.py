from rest_framework import generics, status
from rest_framework.decorators import action
from rest_framework.response import Response
from . import BaseWorkflowView
from ..serializers.OrderSerializers import *
from ..permissions import WorkflowAccessPermission, IsConsultantOrAdmin
import logging

logger = logging.getLogger(__name__)

class OrderDetailView(BaseWorkflowView, generics.RetrieveUpdateAPIView):
    """
    GET /api/orders/{id}/ - 订单详情
    PUT /api/orders/{id}/ - 更新订单
    PATCH /api/orders/{id}/ - 部分更新订单
    """
    queryset = ServiceOrder.objects.all()
    serializer_class = ServiceOrderSerializer
    permission_classes = [WorkflowAccessPermission, IsConsultantOrAdmin]

    # 基于角色过滤查询集
    def get_queryset(self):
        user = self.request.user
        
        logger.debug("开始获取订单查询集", extra={
            'user_id': user.id,
            'username': getattr(user, 'username', None),
            'role': getattr(user, 'role', None)
        })
        
        queryset = ServiceOrder.objects.all()
        
        # 超级管理员和管理员可以看到所有订单
        if user.is_superuser or getattr(user, 'role', None) in ['SA', 'IA']:
            logger.debug("超级用户或管理员，返回全部订单")
            return queryset
            
        # 咨询师只能看到自己负责学生相关的订单
        if getattr(user, 'role', None) == 'CS':
            logger.debug("咨询师角色，仅返回负责学生的订单", extra={'consultant_id': user.id})
            return queryset.filter(student__consultant=user)
            
        logger.debug("未知角色，无权访问订单")
        return queryset.none()
    
    def retrieve(self, request, *args, **kwargs):
        logger.info("收到订单详情请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'order_id': kwargs.get('pk')
        })

        try:
            instance = self.get_object()
        except ServiceOrder.DoesNotExist:
            logger.warning("订单不存在或无权访问", extra={'order_id': kwargs.get('pk')})
            return Response({
                'success': False,
                'message': '订单不存在或无权访问'
            }, status=status.HTTP_404_NOT_FOUND)
        
        # 尝试从缓存获取
        order_data = ServiceOrder.get_cached(instance.id)
        
        if order_data:
            logger.info("订单数据命中缓存", extra={'order_id': instance.id})
            return Response({
                'success': True,
                'data': order_data,
                'from_cache': True
            })
        
        # 缓存未命中，使用序列化器
        logger.debug("订单数据未命中缓存", extra={'order_id': instance.id})
        serializer = self.get_serializer(instance)
        return Response({
            'success': True,
            'data': serializer.data,
            'from_cache': False
        })

    def update(self, request, *args, **kwargs):
        logger.info("收到订单更新请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'order_id': kwargs.get('pk'),
            'update_type': 'partial' if kwargs.get('partial') else 'full'
        })

        try:
            instance = self.get_object()
        except ServiceOrder.DoesNotExist:
            logger.warning("订单不存在或无权访问", extra={'order_id': kwargs.get('pk')})
            return Response({
                'success': False,
                'message': '订单不存在或无权访问'
            }, status=status.HTTP_404_NOT_FOUND)
            
        partial = kwargs.pop('partial', False)
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        if serializer.is_valid():
            # 保存更新前的支付金额
            old_paid_amount = instance.paid_amount
            logger.debug("订单数据验证通过", extra={
                'order_id': instance.id,
                'old_paid_amount': old_paid_amount,
                'new_paid_amount': request.data.get('paid_amount'),
                'total_amount': request.data.get('total_amount')
            })
            
            self.perform_update(serializer)
            
            # 如果是金额相关更新，触发支付状态重算
            # WF-CONTRACT-20261007-src(W-1): paid_amount 已在序列化器层 400 拦截，此处仅保留 total_amount 入口
            if 'total_amount' in request.data:
                instance.refresh_from_db()  # 重新加载实例以获取最新数据
                instance.update_payment_status()
                
                # 重新序列化以获取更新后的状态
                serializer = self.get_serializer(instance)
                logger.info("订单支付信息已更新", extra={
                    'order_id': instance.id,
                    'old_paid_amount': old_paid_amount,
                    'new_paid_amount': instance.paid_amount,
                    'payment_status': instance.payment_status
                })
            
            logger.info("订单更新成功", extra={
                'order_id': instance.id,
                'updated_fields': list(request.data.keys())
            })
            return Response({
                'success': True,
                'message': '订单更新成功',
                'data': serializer.data
            })
        else:
            logger.warning("订单更新数据验证失败", extra={
                'order_id': kwargs.get('pk'),
                'errors': serializer.errors,
                'submitted_data': request.data
            })
            return Response({
                'success': False,
                'message': '订单更新失败',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=True, methods=['post'], url_path='payments')
    # 为订单添加支付记录
    def add_payment(self, request, pk=None):
        logger.info("收到添加支付记录请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'order_id': pk
        })

        try:
            order = self.get_object()
        except ServiceOrder.DoesNotExist:
            logger.warning("订单不存在或无权访问", extra={'order_id': pk})
            return Response({
                'success': False,
                'message': '订单不存在或无权访问'
            }, status=status.HTTP_404_NOT_FOUND)
        
        # 权限检查 - 只有管理员可以添加支付记录
        if not (request.user.is_superuser or getattr(request.user, 'role', None) in ['SA', 'IA']):
            logger.warning("用户无权限添加支付记录", extra={
                'user_id': request.user.id,
                'role': getattr(request.user, 'role', None),
                'order_id': pk
            })
            return Response({
                'success': False,
                'message': '只有管理员可以添加支付记录'
            }, status=status.HTTP_403_FORBIDDEN)
        
        # 添加订单关联
        request.data['order'] = order.id
        
        serializer = PaymentCreateSerializer(data=request.data)
        if serializer.is_valid():
            payment = serializer.save()
            logger.info("支付记录添加成功", extra={
                'payment_id': payment.id,
                'order_id': order.id,
                'amount': payment.amount,
                'payment_method': payment.payment_method
            })
            return Response({
                'success': True,
                'message': '支付记录添加成功',
                'data': PaymentSerializer(payment).data
            }, status=status.HTTP_201_CREATED)
        else:
            logger.warning("支付记录数据验证失败", extra={
                'order_id': pk,
                'errors': serializer.errors,
                'submitted_data': request.data
            })
            return Response({
                'success': False,
                'message': '支付记录添加失败',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['get'], url_path='statistics')
    def get_statistics(self, request):
        logger.info("收到订单统计请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request)
        })

        queryset = self.get_queryset()
        
        stats = {
            'total_orders': queryset.count(),
            'total_amount': sum(order.total_amount for order in queryset) or 0,
            'paid_amount': sum(order.paid_amount for order in queryset) or 0,
        }
        stats['unpaid_amount'] = stats['total_amount'] - stats['paid_amount']
        
        # 按支付状态统计
        payment_status_stats = {}
        for status_code, status_name in ServiceOrder._meta.get_field('payment_status').choices:
            count = queryset.filter(payment_status=status_code).count()
            payment_status_stats[status_name] = count
        
        stats['payment_status_stats'] = payment_status_stats
        
        serializer = OrderStatisticsSerializer(stats)
        
        logger.info("订单统计完成", extra={
            'total_orders': stats['total_orders'],
            'total_amount': stats['total_amount'],
            'paid_amount': stats['paid_amount'],
            'unpaid_amount': stats['unpaid_amount']
        })
        
        return Response({
            'success': True,
            'data': serializer.data
        })