from rest_framework import generics, status
from rest_framework.response import Response

from . import BaseWorkflowView
from ..models import ServiceProduct
from ..serializers.ProductSerializers import ServiceProductSerializer
from ..permissions import WorkflowAccessPermission, IsOrderAdmin


class ProductDetailView(BaseWorkflowView, generics.RetrieveUpdateDestroyAPIView):
    """
    GET/PUT/PATCH/DELETE /workflow/api/products/{pk}/

    删除策略（立项 §三 ⑦）：已有订单的产品禁止物理删除，返回 400 引导改为「停用」。
    """
    queryset = ServiceProduct.objects.all()
    serializer_class = ServiceProductSerializer
    permission_classes = [WorkflowAccessPermission, IsOrderAdmin]

    def retrieve(self, request, *args, **kwargs):
        instance = self.get_object()
        return Response({
            'success': True,
            'data': self.get_serializer(instance).data,
        })

    def update(self, request, *args, **kwargs):
        partial = kwargs.pop('partial', False)
        instance = self.get_object()
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        if not serializer.is_valid():
            return Response({
                'success': False,
                'message': '产品更新失败',
                'errors': serializer.errors,
            }, status=status.HTTP_400_BAD_REQUEST)
        serializer.save()
        return Response({
            'success': True,
            'message': '产品已更新',
            'data': serializer.data,
        })

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        used = instance.orders.count()
        if used:
            return Response({
                'success': False,
                'message': f'该产品已有 {used} 笔订单，不能删除；如需下架请改为「停用」。',
            }, status=status.HTTP_400_BAD_REQUEST)
        instance.delete()
        return Response({
            'success': True,
            'message': '产品已删除',
        }, status=status.HTTP_200_OK)
