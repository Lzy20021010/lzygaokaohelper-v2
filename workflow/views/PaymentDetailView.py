from rest_framework import generics, status
from rest_framework.response import Response
from . import BaseWorkflowView
from ..models import Payment, ServiceOrder
from ..serializers.OrderSerializers import PaymentSerializer
from ..permissions import WorkflowAccessPermission, IsOrderAdmin
import logging

logger = logging.getLogger(__name__)

class PaymentDetailView(BaseWorkflowView, generics.RetrieveUpdateDestroyAPIView):
    """
    GET /api/payments/{id}/ - 获取支付记录详情
    PUT /api/payments/{id}/ - 更新支付记录
    DELETE /api/payments/{id}/ - 删除支付记录
    """
    queryset = Payment.objects.all()
    serializer_class = PaymentSerializer
    permission_classes = [WorkflowAccessPermission, IsOrderAdmin]

    def get_queryset(self):
        user = self.request.user
        
        logger.debug("开始获取支付记录查询集", extra={
            'user_id': user.id,
            'username': getattr(user, 'username', None),
            'role': getattr(user, 'role', None)
        })
        
        queryset = Payment.objects.all()

        # 超级管理员和管理员可以看到所有支付记录
        if user.is_superuser or getattr(user, 'role', None) in ['SA', 'IA']:
            logger.debug("超级用户或管理员，返回全部支付记录")
            return queryset

        # 订单功能不对咨询师开放（Lzy 2026-11-15 裁定）；权限类已拦，此处再收一道
        if getattr(user, 'role', None) == 'CS':
            return queryset.none()

        logger.debug("未知角色，无权访问支付记录")
        return queryset.none()

    def retrieve(self, request, *args, **kwargs):
        logger.info("收到支付记录详情请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'payment_id': kwargs.get('pk')
        })

        instance = self.get_object()
        
        # 尝试从缓存获取
        payment_data = Payment.get_cached(instance.id)
        
        if payment_data:
            logger.info("支付记录命中缓存", extra={'payment_id': instance.id})
            return Response({
                'success': True,
                'data': payment_data,
                'from_cache': True
            })
        
        # 缓存未命中，使用序列化器
        logger.debug("支付记录未命中缓存", extra={'payment_id': instance.id})
        serializer = self.get_serializer(instance)
        return Response({
            'success': True,
            'data': serializer.data,
            'from_cache': False
        })

    def update(self, request, *args, **kwargs):
        logger.info("收到支付记录更新请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'payment_id': kwargs.get('pk'),
            'update_type': 'partial' if kwargs.get('partial') else 'full'
        })

        partial = kwargs.pop('partial', False)
        instance = self.get_object()

        # T75：名下有退款的原笔不得再修改（否则退款对应的金额基准会被悄悄改掉）
        if instance.refund_of_id is None and instance.refunds.exists():
            return Response({
                'success': False,
                'message': '该支付记录已有退款记录，不能修改。如需更正，请先删除对应的退款记录。'
            }, status=status.HTTP_400_BAD_REQUEST)
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        if not serializer.is_valid():
            # 前端拦截器只认 message／error／detail，把首条原因提到 message，保证能弹出来
            first_message = ''
            for value in serializer.errors.values():
                if isinstance(value, (list, tuple)) and value:
                    first_message = str(value[0])
                else:
                    first_message = str(value)
                break
            return Response({
                'success': False,
                'message': first_message or '支付记录更新失败',
                'errors': serializer.errors,
            }, status=status.HTTP_400_BAD_REQUEST)
        self.perform_update(serializer)
        logger.info("支付记录更新成功", extra={
            'payment_id': instance.id,
            'order_id': instance.order_id,
            'amount': instance.amount,
            'payment_method': instance.payment_method,
            'updated_fields': list(request.data.keys())
        })
        
        return Response({
            'success': True,
            'message': '支付记录更新成功',
            'data': serializer.data
        })

    def destroy(self, request, *args, **kwargs):
        logger.info("收到删除支付记录请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'payment_id': kwargs.get('pk')
        })

        # 只有管理员可以删除支付记录
        if not (request.user.is_superuser or getattr(request.user, 'role', None) in ['SA', 'IA']):
            logger.warning("用户无权限删除支付记录", extra={
                'user_id': request.user.id,
                'role': getattr(request.user, 'role', None),
                'payment_id': kwargs.get('pk')
            })
            return Response({
                'success': False,
                'message': '只有管理员可以删除支付记录'
            }, status=status.HTTP_403_FORBIDDEN)

        instance = self.get_object()

        # 名下有退款的原笔不得删除（Lzy 11-18 16:18 裁定，旧「删原笔连带删退款」作废）。
        # refund_of 是 on_delete=CASCADE，只删代码不加拦截会被数据库静默带走退款行。
        if instance.refund_of_id is None and instance.refunds.exists():
            return Response({
                'success': False,
                'message': (
                    f'该支付记录已有 {instance.refunds.count()} 笔退款记录，不能删除。'
                    f'如需删除，请先删除对应的退款记录。'
                )
            }, status=status.HTTP_400_BAD_REQUEST)

        payment_amount = instance.amount
        order_id = instance.order_id

        logger.debug("准备删除支付记录", extra={
            'payment_id': instance.id,
            'amount': payment_amount,
            'order_id': order_id,
        })

        self.perform_destroy(instance)
        
        # 从数据库重新获取订单并更新支付状态
        try:
            order = ServiceOrder.objects.get(pk=order_id)
            order.update_payment_status()
            logger.info("支付记录已删除，订单支付状态已更新", extra={
                'payment_id': instance.id,
                'order_id': order_id,
                'payment_amount': payment_amount
            })
        except ServiceOrder.DoesNotExist:
            logger.warning("关联订单不存在，跳过支付状态更新", extra={
                'payment_id': instance.id,
                'missing_order_id': order_id
            })
            pass  # 订单可能已被删除

        logger.info("支付记录删除成功", extra={
            'payment_id': instance.id,
            'order_id': order_id,
            'amount': payment_amount
        })
        
        message = f'支付记录 (¥{payment_amount}) 删除成功，订单支付状态已更新'

        return Response({'success': True, 'message': message}, status=status.HTTP_200_OK)