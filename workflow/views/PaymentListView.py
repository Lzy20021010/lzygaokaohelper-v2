from rest_framework import generics, status
from rest_framework.response import Response
from . import BaseWorkflowView
from ..models import Payment, ServiceOrder
from ..serializers.OrderSerializers import PaymentSerializer, PaymentCreateSerializer
from ..permissions import WorkflowAccessPermission, IsConsultantOrAdmin
import logging

logger = logging.getLogger(__name__)

class PaymentListView(BaseWorkflowView, generics.ListCreateAPIView):
    """
    GET /api/orders/{order_id}/payments/ - 获取订单的支付记录列表
    POST /api/orders/{order_id}/payments/ - 为订单添加支付记录
    """
    serializer_class = PaymentSerializer
    permission_classes = [WorkflowAccessPermission, IsConsultantOrAdmin]

    def get_queryset(self):
        order_id = self.kwargs['order_id']
        
        logger.debug("开始获取支付记录查询集", extra={
            'user_id': self.request.user.id if self.request.user.is_authenticated else None,
            'username': getattr(self.request.user, 'username', None),
            'role': getattr(self.request.user, 'role', None),
            'order_id': order_id
        })
        
        queryset = Payment.objects.filter(order_id=order_id)

        user = self.request.user
        # 超级管理员和管理员可以看到所有支付记录
        if user.is_superuser or getattr(user, 'role', None) in ['SA', 'IA']:
            logger.debug("超级用户或管理员，返回全部相关支付记录")
            return queryset

        # 咨询师只能看到自己负责学生相关的支付记录
        if getattr(user, 'role', None) == 'CS':
            result = queryset.filter(order__student__consultant=user)
            logger.debug("咨询师角色，返回负责学生的支付记录", extra={'consultant_id': user.id})
            return result

        logger.debug("未知角色，无权访问支付记录")
        return queryset.none()

    def list(self, request, *args, **kwargs):
        order_id = self.kwargs['order_id']
        
        logger.info("收到获取支付记录列表请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'order_id': order_id
        })

        # 使用缓存方法获取数据
        payments = Payment.get_list_by_order_cached(order_id, user=request.user)  # R12: 补传 user，避免恒空分支
        
        logger.info("成功获取支付记录列表", extra={
            'order_id': order_id,
            'payment_count': len(payments)
        })
        
        return Response({
            'success': True,
            'data': payments,
            'count': len(payments)
        })

    def create(self, request, order_id):
        logger.info("收到创建支付记录请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'order_id': order_id
        })

        # 确保支付记录关联到正确的订单
        request.data['order'] = order_id

        # 权限检查 - 只有管理员可以添加支付记录
        if not (request.user.is_superuser or getattr(request.user, 'role', None) in ['SA', 'IA']):
            logger.warning("用户无权限添加支付记录", extra={
                'user_id': request.user.id,
                'role': getattr(request.user, 'role', None),
                'order_id': order_id
            })
            return Response({
                'success': False,
                'message': '只有管理员可以添加支付记录'
            }, status=status.HTTP_403_FORBIDDEN)

        # 验证订单是否存在
        try:
            order = ServiceOrder.objects.get(id=order_id)
            logger.debug("订单存在验证通过", extra={
                'order_id': order_id,
                'total_amount': order.total_amount,
                'current_paid': order.paid_amount
            })
        except ServiceOrder.DoesNotExist:
            logger.warning("订单不存在", extra={'order_id': order_id})
            return Response({
                'success': False,
                'message': '订单不存在'
            }, status=status.HTTP_404_NOT_FOUND)

        # WF-CONTRACT-20261007-src(W-3): 已付清（PD）订单不允许再新增支付记录
        if order.payment_status == 'PD':
            logger.warning("订单已付清，拒绝新增支付记录", extra={
                'user_id': request.user.id if request.user.is_authenticated else None,
                'role': getattr(request.user, 'role', None),
                'order_id': order_id,
                'payment_status': order.payment_status,
                'paid_amount': str(order.paid_amount),
                'total_amount': str(order.total_amount),
            })
            return Response({
                'success': False,
                'message': '订单已付清，不能新增支付记录',
                'errors': {'order': ['订单已付清，不能新增支付记录']}
            }, status=status.HTTP_400_BAD_REQUEST)

        serializer = PaymentCreateSerializer(data=request.data)
        if serializer.is_valid():
            payment = serializer.save()
            logger.info("支付记录创建成功", extra={
                'payment_id': payment.id,
                'order_id': order_id,
                'amount': payment.amount,
                'payment_method': payment.payment_method,
                'created_by': request.user.username
            })
            return Response({
                'success': True,
                'message': '支付记录添加成功',
                'data': PaymentSerializer(payment).data
            }, status=status.HTTP_201_CREATED)
        else:
            logger.warning("支付记录数据验证失败", extra={
                'order_id': order_id,
                'errors': serializer.errors,
                'submitted_data': request.data
            })
            return Response({
                'success': False,
                'message': '支付记录添加失败',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)