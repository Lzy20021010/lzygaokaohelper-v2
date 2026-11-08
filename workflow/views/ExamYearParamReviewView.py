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
        # 🔴 UAT-P[3]（Lzy 2026-11-08）：禁止「生效值为空」的审定。
        #    审定值必须是数值（正负数 / 正负小数 / 零）；null / str / bool 一律 400。
        #    不使用的参数按 0 审定（0 是合法数值，不特殊处理）。
        if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
            return Response(
                {'detail': '审定值必须是数值（可正可负、可小数、可为零），不允许为空或非数值；'
                           '不使用的参数请填 0'},
                status=status.HTTP_400_BAD_REQUEST)
        if obj.status == ExamYearParam.STATUS_NEEDS_MARK and not note:
            return Response({'detail': 'needs_mark 参数确认时必须填写理由（note）'},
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

        # UAT-I：依赖参数审定 → 联动重算下游 k 键（同步 derive 毫秒级；失败仅记日志不影响审定响应）
        _LINK_DEPS = ('total_candidates', 'benke_line_rank', 'jc_plan_total', 'fj_pu_plan',
                      'second_round_plan_delta', 'pub_regular_rank', 'pub_actual_low_rank',
                      'k_plan_benke', 'k_plan_zhuanke', 'jc_plan_delta')
        if obj.param_key in _LINK_DEPS:
            from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
            ScoreRankConverter.clear_cache()
        if obj.param_key in _LINK_DEPS:
            import logging
            from django.core.management import call_command
            from ai_analysis.management.commands.derive_exam_params import YEARS as _DERIVE_YEARS
            for _y in (obj.admission_year, obj.admission_year + 1):
                if _y in _DERIVE_YEARS:
                    try:
                        call_command('derive_exam_params', exam_type=obj.exam_type,
                                     candidate_type=obj.candidate_type, year=_y)
                    except Exception:
                        logging.getLogger(__name__).warning(
                            'UAT-I 联动重算失败 %s/%s/%s', obj.exam_type, obj.candidate_type, _y,
                            exc_info=True)

        obj.refresh_from_db()
        return Response(ExamYearParamSerializer(obj).data, status=status.HTTP_200_OK)