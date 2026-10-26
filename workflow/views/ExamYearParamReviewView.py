from rest_framework import status
from rest_framework.response import Response
from django.utils import timezone
from django.db import transaction
from . import BaseWorkflowView
from ..models import ExamYearParam
from ..serializers.ExamYearParamSerializers import (
    ExamYearParamSerializer, ExamYearParamReviewSerializer,
)
from ..permissions import WorkflowAccessPermission


class ExamYearParamReviewView(BaseWorkflowView):
    """
    POST /workflow/api/exam-params/{pk}/review/
    body: {"value": <任意 JSON 标量或 null>, "note": "<理由>"}
    """
    permission_classes = [WorkflowAccessPermission]        # 🔴 只此一个，见 T-1

    def post(self, request, pk):
        # —— T-2：CS 只读，写入口显式拒绝 ——
        role = getattr(request.user, 'role', None)
        if not request.user.is_superuser and role not in ('SA', 'IA'):
            return Response({'detail': '无权审定考情参数（仅 SA / IA 可审定）'},
                            status=status.HTTP_403_FORBIDDEN)

        try:
            obj = ExamYearParam.objects.select_related('reviewed_by').get(pk=pk)
        except ExamYearParam.DoesNotExist:
            return Response({'detail': '参数不存在'}, status=status.HTTP_404_NOT_FOUND)

        # —— T-5：批量入口一律 400 ——
        if not isinstance(request.data, dict):
            return Response({'detail': '请求体必须是单个对象'}, status=status.HTTP_400_BAD_REQUEST)
        for bad in ('decisions', 'items', 'params', 'ids'):
            if bad in request.data:
                return Response(
                    {'detail': '审定不支持批量：一次只能提交一个参数'},
                    status=status.HTTP_400_BAD_REQUEST)

        ser = ExamYearParamReviewSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        value = ser.validated_data['value']
        note = (ser.validated_data.get('note') or '').strip()

        # —— 3.1 校验语义 ——
        if obj.status == ExamYearParam.STATUS_NEEDS_MARK and not note:
            return Response({'detail': 'needs_mark 参数确认时必须填写理由（note）'},
                            status=status.HTTP_400_BAD_REQUEST)
        if value is None and not note:
            return Response({'detail': '审定值为空时必须填写理由（note）'},
                            status=status.HTTP_400_BAD_REQUEST)

        with transaction.atomic():
            # 🔴 T-4：只写审定侧，suggested_value 一个字节都不碰
            ExamYearParam.objects.filter(pk=obj.pk).update(
                reviewed_value=value,
                status=ExamYearParam.STATUS_REVIEWED,
                reviewed_by=request.user,
                reviewed_at=timezone.now(),
                note=note,
                updated_at=timezone.now(),
            )

        obj.refresh_from_db()
        return Response(ExamYearParamSerializer(obj).data, status=status.HTTP_200_OK)