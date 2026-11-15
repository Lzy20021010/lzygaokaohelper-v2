"""AIGC 报告流式生成（SSE）：先给「生成中」，后台线程产出后一次性给全文。

🔴 生成仍走既有 AIGCReportGenerator（缓存 / AnalysisRequest 逻辑一字不改）；
🔴 Bearer token 由前端 fetch 带自定义头，原生 EventSource 不支持，故不提供 EventSource 入口。
"""
import json
import logging
import queue
import threading
import time

from django.db import connections
from django.http import StreamingHttpResponse
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from workflow.models import Plan
from ai_analysis.views.BaseAIAnalysisView import BaseAIAnalysisView
from ai_analysis.permissions import AIAnalysisAccessPermission, IsConsultantOrAdmin
from ai_analysis.services.ReportGenerator import AIGCReportGenerator

logger = logging.getLogger(__name__)

SSE_TIMEOUT = 300
SSE_HEARTBEAT = 15
VALID_TYPES = ('IN', 'OP', 'CO')


def _frame(event, payload):
    return 'event: %s\ndata: %s\n\n' % (
        event, json.dumps(payload, ensure_ascii=False, default=str))


class ReportStreamView(BaseAIAnalysisView, APIView):
    """GET /ai_analysis/api/report-stream/<plan_id>/?report_type=IN&force=0"""

    permission_classes = [AIAnalysisAccessPermission, IsConsultantOrAdmin]

    def get(self, request, plan_id):
        report_type = request.query_params.get('report_type', 'IN')
        if report_type not in VALID_TYPES:
            return Response({'success': False, 'message': '报告类型不支持'},
                            status=status.HTTP_400_BAD_REQUEST)
        force = request.query_params.get('force') in ('1', 'true', 'True')
        try:
            plan = Plan.objects.get(pk=plan_id)
            self.check_object_permissions(request, plan)
        except Plan.DoesNotExist:
            return Response({'success': False, 'message': '方案不存在'},
                            status=status.HTTP_404_NOT_FOUND)

        q = queue.Queue()

        def _produce():
            try:
                if force:
                    # 与 ReportGenerationView.post 的「强制重新生成」同口径
                    import hashlib
                    from common.utils.CacheManager import CacheManager
                    from ai_analysis.models import AnalysisRequest
                    _stream_rev = CacheManager.get_revision('p%s' % plan.id)
                    key = CacheManager.get_key(
                        'ai_analysis', 'report',
                        'gen:p%s:r%s:' % (plan.id, _stream_rev) + hashlib.md5(
                            ('plan:%s:report:%s' % (plan.id, report_type)).encode('utf-8')
                        ).hexdigest())
                    CacheManager.delete(key)
                    AnalysisRequest.objects.filter(
                        student=plan.student, request_type='RP',
                        input_data__plan_id=plan.id,
                        input_data__report_type=report_type).delete()
                data = AIGCReportGenerator().generate_report(plan, report_type)
                q.put(('done', data))
            except Exception as exc:
                logger.exception('报告流式生成失败', extra={'plan_id': plan_id})
                q.put(('error', str(exc)))
            finally:
                connections.close_all()

        response = StreamingHttpResponse(
            self._events(q, _produce),
            content_type='text/event-stream; charset=utf-8')
        response['Cache-Control'] = 'no-cache'
        response['X-Accel-Buffering'] = 'no'
        return response

    @staticmethod
    def _events(q, producer):
        yield _frame('status', {'message': '正在整理内容，请稍候'})
        threading.Thread(target=producer, daemon=True).start()
        deadline = time.time() + SSE_TIMEOUT
        while True:
            try:
                kind, payload = q.get(timeout=SSE_HEARTBEAT)
            except queue.Empty:
                if time.time() >= deadline:
                    yield _frame('error', {'message': '生成时间较长，请稍后重试'})
                    return
                yield ': keepalive\n\n'
                continue
            if kind == 'done':
                yield _frame('done', payload)
            else:
                yield _frame('error', {'message': '报告生成失败，请重试'})
            return
