# -*- coding: utf-8 -*-
"""UAT-M：考情参数一键重算（SA/IA 可，CS 403）。

POST /workflow/api/exam-params/recalculate/
body: {"exam_type": "GK", "candidate_type": "WL", "year": 2026}  # 三参皆可省
resp: {"summary": ["GK/WL/2026 updated=.."], "updated": <int>}
"""
import json
import logging

from rest_framework import status
from rest_framework.response import Response

from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
from . import BaseWorkflowView
from ..permissions import WorkflowAccessPermission

logger = logging.getLogger(__name__)


class ExamYearParamRecalcView(BaseWorkflowView):
    permission_classes = [WorkflowAccessPermission]

    def post(self, request):
        role = getattr(request.user, 'role', None)
        if not request.user.is_superuser and role not in ('SA', 'IA'):
            return Response({'detail': '无权重算考情参数（仅 SA / IA 可重算）'},
                            status=status.HTTP_403_FORBIDDEN)

        data = request.data if isinstance(request.data, dict) else {}
        kwargs = {}
        for k in ('exam_type', 'candidate_type', 'year'):
            if data.get(k) not in (None, ''):
                kwargs[k] = int(data[k]) if k == 'year' else data[k]

        from django.core.management import call_command
        from io import StringIO

        ScoreRankConverter.clear_cache()
        buf = StringIO()
        try:
            call_command('derive_exam_params', stdout=buf, **kwargs)
        except Exception:
            logger.error('UAT-M 重算失败', exc_info=True)
            return Response({'detail': '重算失败，详见后端日志'},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)

        lines = [x for x in buf.getvalue().splitlines() if x.strip()]
        updated = 0
        for ln in lines:
            try:
                updated += int(json.loads(ln).get('updated', 0))
            except (ValueError, TypeError):
                continue
        return Response({'summary': lines, 'updated': updated}, status=status.HTTP_200_OK)
