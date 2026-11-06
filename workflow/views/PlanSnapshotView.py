"""A7-IMPL：方案快照列表 / 回滚 / AI 复制为 CS（Lzy 2026-11-06 定稿口径）。

- GET  /workflow/api/plans/{pk}/snapshots/  快照列表（倒序）
- POST /workflow/api/plans/{pk}/rollback/   body {"snapshot_id": N}
    语义：先把当前 content 压快照（reason='rollback'），再把所选快照内容写回
- POST /workflow/api/plans/{pk}/copy/       AI 方案复制为 CS 方案（AI 只读的唯一修改通道）
"""
import copy
import logging

from django.db import transaction
from rest_framework import status
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.response import Response
from rest_framework.views import APIView

from . import BaseWorkflowView
from ..models import Plan, PlanSnapshot
from ..permissions import WorkflowAccessPermission, IsConsultantOrAdmin
from ..serializers.PlanSerializers import PlanDetailSerializer

logger = logging.getLogger(__name__)


def _get_plan_for(request, pk):
    """与 PlanDetailView.get_object 同口径的归属校验。"""
    try:
        plan = Plan.objects.select_related('student').get(pk=pk)
    except Plan.DoesNotExist:
        raise NotFound('方案不存在')
    if (getattr(request.user, 'role', None) == 'CS'
            and not request.user.is_superuser
            and plan.student.consultant != request.user):
        raise PermissionDenied('您无权访问该方案')
    return plan


class PlanSnapshotListView(BaseWorkflowView, APIView):
    """快照列表（只读）。"""

    permission_classes = [WorkflowAccessPermission, IsConsultantOrAdmin]

    def get(self, request, pk):
        plan = _get_plan_for(request, pk)
        data = [{
            'id': s.id,
            'reason': s.reason,
            'created_at': s.created_at,
            'content': s.content,
        } for s in plan.snapshots.all()]
        return Response({'success': True, 'data': data})


class PlanRollbackView(BaseWorkflowView, APIView):
    """回滚：当前内容先存档（reason='rollback'），再写回所选快照内容。"""

    permission_classes = [WorkflowAccessPermission, IsConsultantOrAdmin]

    def post(self, request, pk):
        plan = _get_plan_for(request, pk)
        snapshot = plan.snapshots.filter(pk=request.data.get('snapshot_id')).first()
        if snapshot is None:
            return Response({'success': False, 'message': '快照不存在'},
                            status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            if plan.content != snapshot.content:
                PlanSnapshot.objects.create(
                    plan=plan, content=plan.content, reason='rollback')
            plan.content = snapshot.content
            plan.save(update_fields=['content', 'updated_at'])
        logger.info('方案已回滚', extra={
            'plan_id': plan.id, 'snapshot_id': snapshot.id,
            'user_id': request.user.id,
        })
        return Response({'success': True, 'message': '已回滚到所选版本',
                         'data': PlanDetailSerializer(plan).data})


class PlanCopyView(BaseWorkflowView, APIView):
    """AI 方案复制为 CS 方案（深拷贝 content，两行互不共享引用）。"""

    permission_classes = [WorkflowAccessPermission, IsConsultantOrAdmin]

    def post(self, request, pk):
        plan = _get_plan_for(request, pk)
        if plan.type != 'AI':
            return Response({'success': False, 'message': '仅 AI 方案需要复制为 CS 方案'},
                            status=status.HTTP_400_BAD_REQUEST)
        with transaction.atomic():
            new_plan = Plan.objects.create(
                student=plan.student,
                name=f'{plan.name}（CS副本）'[:50],
                type='CS',
                content=copy.deepcopy(plan.content),
                is_final=False,
            )
        logger.info('AI 方案已复制为 CS', extra={
            'src_plan_id': plan.id, 'new_plan_id': new_plan.id,
            'user_id': request.user.id,
        })
        return Response({'success': True, 'message': '已复制为 CS 方案，可修改后保存',
                         'data': PlanDetailSerializer(new_plan).data},
                        status=status.HTTP_201_CREATED)
