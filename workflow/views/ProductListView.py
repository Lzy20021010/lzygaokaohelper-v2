from common.province import normalize_province
from rest_framework import generics, status
from rest_framework.response import Response

from . import BaseWorkflowView
from ..models import ServiceProduct
from ..serializers.ProductSerializers import ServiceProductSerializer
from ..permissions import WorkflowAccessPermission, IsOrderAdmin


class ProductListView(BaseWorkflowView, generics.ListCreateAPIView):
    """
    GET  /workflow/api/products/   服务产品列表
    POST /workflow/api/products/   新建产品

    query：province=<FJ|JS|福建|江苏>  按服务省份过滤（代码与中文都接受，内部统一折成代码）
           exam_type=<GK|VE>         按适用考试类型过滤（只含明确包含该类型的产品）
           include_inactive=1        含停用产品（默认只回启用的）
           keyword=<片段>            产品名称模糊匹配

    带 province／exam_type 调用时，每条记录额外输出 `final_price`（该组合下的实际定价）：
    新建订单直接拿它带出总额，前端不需要重写定价优先级。
    权限：与订单同域，仅 SA/IA/超管（产品定价属经营信息，不对 CS 开放）
    """
    serializer_class = ServiceProductSerializer
    permission_classes = [WorkflowAccessPermission, IsOrderAdmin]

    def get_queryset(self):
        qs = ServiceProduct.objects.all()
        p = self.request.query_params

        if p.get('include_inactive') not in ('1', 'true', 'True'):
            qs = qs.filter(is_active=True)

        keyword = p.get('keyword')
        if keyword:
            qs = qs.filter(name__icontains=keyword)

        return qs

    def list(self, request, *args, **kwargs):
        rows = list(self.get_queryset())
        # 🔴 省份过滤放在应用层：MySQL 上 JSONField 的 contains lookup 对数组的处理
        #    随版本有差异（`__contains=[x]` 与 `__contains=x` 语义不同），而产品表只有
        #    几十行，应用层过滤零风险。**不要**改成 provinces__contains。
        province = normalize_province(self.request.query_params.get('province'))
        if province:
            rows = [p for p in rows if province in (p.provinces or [])]
        # 考试类型多选后是 JSONField，过滤同样放应用层（与省份一致的取舍）。
        # 口径变化：产品不再有「不限」，因此**只返回明确包含该类型的产品**。
        exam_type = (self.request.query_params.get('exam_type') or '').strip().upper()
        if exam_type:
            rows = [p for p in rows if exam_type in (p.exam_types or [])]
        data = self.get_serializer(
            rows,
            many=True,
            context={
                'price_province': province or '',
                'price_exam_type': exam_type,
            },
        ).data
        return Response({
            'success': True,
            'data': data,
            'count': len(data),
        })

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        if not serializer.is_valid():
            return Response({
                'success': False,
                'message': '产品创建失败',
                'errors': serializer.errors,
            }, status=status.HTTP_400_BAD_REQUEST)
        product = serializer.save()
        return Response({
            'success': True,
            'message': '产品创建成功',
            'data': self.get_serializer(product).data,
        }, status=status.HTTP_201_CREATED)
