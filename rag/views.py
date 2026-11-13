"""RAG 检索接口（M2-10）。

POST /rag/api/search/
- 请求：{'query': str, 'criteria': dict|None, 'top_k': int|None,
         'strategy': str|None, 'structured_mode': str|None,
         'include_raw': bool|None, 'include_numeric': bool|None,
         'student_id': int|None（补 ref_rank/ref_score）}
- 响应 200：{'query', 'count', 'truncated', 'degraded', 'message', 'results': [...]}
- 错误 400：{'error': <异常类名>, 'detail': <说明>, 'query': <原样回显>}
- 未知顶层键 / 非法参数 → 400（报错从严，不静默）；未预期 → 500（logger.exception）
- 权限：复用 ai_analysis.permissions.AIAnalysisAccessPermission（SA/IA/CS/superuser）
- 🔴 不暴露 query_vector / output_fields（出现在请求体即 400）
"""
import logging

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from ai_analysis.permissions import AIAnalysisAccessPermission
from rag.retrieval import HybridError, StructuredError, BM25Error, CitationError
from rag.services import RAGSearchError, TextLookupError, get_search_service

logger = logging.getLogger(__name__)

ALLOWED_BODY_KEYS = {'query', 'criteria', 'top_k', 'strategy',
                     'structured_mode', 'include_raw', 'include_numeric', 'student_id'}
FORBIDDEN_BODY_KEYS = {'query_vector', 'output_fields'}
_PARAM_ERRORS = (HybridError, StructuredError, BM25Error, CitationError,
                 RAGSearchError, TextLookupError)


class RAGSearchView(APIView):
    permission_classes = [AIAnalysisAccessPermission]

    def post(self, request):
        body = request.data
        if not isinstance(body, dict):
            return Response({'error': 'BadRequest', 'detail': '请求体必须为 JSON 对象', 'query': None},
                            status=status.HTTP_400_BAD_REQUEST)
        unknown = set(body) - ALLOWED_BODY_KEYS
        if unknown:
            forbidden = unknown & FORBIDDEN_BODY_KEYS
            if forbidden:
                detail = f'本接口不接受参数 {sorted(forbidden)}（output_fields 由服务层从契约固定；query_vector 仅限内部/离线）'
            else:
                detail = f'未知请求字段 {sorted(unknown)}'
            return Response({'error': 'BadRequest', 'detail': detail, 'query': body.get('query')},
                            status=status.HTTP_400_BAD_REQUEST)
        q = body.get('query')
        if not isinstance(q, str) or q.strip() == '':
            return Response({'error': 'BadRequest', 'detail': 'query 必填且须为非空字符串', 'query': q},
                            status=status.HTTP_400_BAD_REQUEST)
        try:
            payload = get_search_service().search(
                q,
                criteria=body.get('criteria'),
                top_k=body.get('top_k'),
                strategy=body.get('strategy'),
                structured_mode=body.get('structured_mode'),
                include_raw=body.get('include_raw'),
                include_numeric=body.get('include_numeric'),
                student_id=body.get('student_id'),
            )
            return Response(payload, status=status.HTTP_200_OK)
        except _PARAM_ERRORS as e:
            logger.warning('RAG 检索参数错误', extra={'error': type(e).__name__, 'detail': str(e)[:200]})
            return Response({'error': type(e).__name__, 'detail': str(e), 'query': q},
                            status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.exception('RAG 检索未预期异常')
            # BE-W20-10：异常类名随 detail 透出，现场截图即可定位（不带堆栈、不带内网地址）
            return Response({'error': 'InternalError',
                             'detail': f'检索服务内部错误（{type(e).__name__}），请稍后重试',
                             'query': q},
                            status=status.HTTP_500_INTERNAL_SERVER_ERROR)
