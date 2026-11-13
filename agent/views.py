# -*- coding: utf-8 -*-
"""W14-4 · 全局指令端点。"""
import logging

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from workflow.models import Student

from .command import parse_command_auto

logger = logging.getLogger(__name__)


class CommandView(APIView):
    """POST /agent/api/command/

    🔴 只解析不执行：返回动作列表，前端应用到编辑区后由用户显式保存。
    """

    permission_classes = [IsAuthenticated]

    def post(self, request):
        text = str(request.data.get('text') or '').strip()
        if not text:
            return Response({'success': False, 'message': '指令文本为空'},
                            status=status.HTTP_400_BAD_REQUEST)
        if len(text) > 1000:
            return Response({'success': False, 'message': '指令文本超过 1000 字'},
                            status=status.HTTP_400_BAD_REQUEST)

        raw_sid = request.data.get('student_id')
        try:
            student_id = int(raw_sid)
        except (TypeError, ValueError):
            return Response({'success': False, 'message': 'student_id 非法'},
                            status=status.HTTP_400_BAD_REQUEST)
        if not Student.objects.filter(pk=student_id).exists():
            return Response({'success': False, 'message': '考生不存在'},
                            status=status.HTTP_404_NOT_FOUND)

        try:
            current_count = int(request.data.get('current_count') or 0)
        except (TypeError, ValueError):
            current_count = 0

        rows = request.data.get('rows')
        if rows is not None and not isinstance(rows, list):
            return Response({'success': False, 'message': 'rows 必须为数组'},
                            status=status.HTTP_400_BAD_REQUEST)
        if isinstance(rows, list) and len(rows) > 40:
            rows = rows[:40]

        try:
            data_year = int(request.data.get('data_year') or 0) or None
        except (TypeError, ValueError):
            data_year = None
        if data_year is not None and not (2000 <= data_year <= 2100):
            data_year = None

        result = parse_command_auto(text, student_id, current_count, rows, data_year)
        logger.info('agent.command', extra={
            'student_id': student_id,
            'ops': [a['op'] for a in result['actions']],
            'source': result.get('source'),
            'user': getattr(request.user, 'username', None),
        })
        return Response({'success': True, **result}, status=status.HTTP_200_OK)
