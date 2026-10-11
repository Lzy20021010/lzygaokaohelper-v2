"""RAG 检索服务层（M2-10）：三路召回 → 融合 → 溯源 → 语料原文。

- 串联：HybridRetriever.search → CitationBuilder.build → TextLookup（text 组装）。
- output_fields 恒定 = CITATION_FIELDS 去掉锚点（非锚点 5 键）——从契约派生，规避 M2-9-OC-2。
- search(query 与 query_vector 恰一)：HTTP 层只走 query；query_vector 仅供离线/内部自测。
- 每请求成本（已知、本期不优化）：1 次 embedding（文本路）+ 三路候选召回 + 恒批量 DB 回查 + text 内存查表。
- 只读；确定性；非法参数 RAGSearchError（不静默）。
"""
import logging

from django.conf import settings

from rag.contracts.metadata import CITATION_FIELDS
from rag.retrieval import HybridRetriever, CitationBuilder

logger = logging.getLogger(__name__)

ANCHOR_FIELD = 'admission_data_id'
QUERY_OUTPUT_FIELDS = tuple(f for f in CITATION_FIELDS if f != ANCHOR_FIELD)   # 非锚点 5 键，派生不硬编码


class RAGSearchError(RuntimeError):
    pass


class RAGSearchService:
    def __init__(self):
        self.cfg = settings.RAG_SEARCH_CONFIG
        self._hybrid = None
        self._citation = None
        self._text = None

    def _hybrid_retriever(self):
        if self._hybrid is None:
            self._hybrid = HybridRetriever()
        return self._hybrid

    def _citation_builder(self):
        if self._citation is None:
            self._citation = CitationBuilder()
        return self._citation

    def _text_lookup(self):
        if self._text is None:
            from .text_lookup import TextLookup
            self._text = TextLookup()
        return self._text

    def search(self, query=None, *, query_vector=None, criteria=None, top_k=None,
               strategy=None, structured_mode=None, candidate_k=None,
               include_raw=None, include_numeric=None):
        has_q = isinstance(query, str) and query.strip() != ''
        has_v = query_vector is not None
        if has_q == has_v:
            raise RAGSearchError('query 与 query_vector 必须恰好提供一个（query 须为非空 str）')
        if isinstance(query, str) and query.strip() == '' and query_vector is None:
            raise RAGSearchError('query 不得为空串')
        if criteria is not None and not isinstance(criteria, dict):
            raise RAGSearchError('criteria 必须为 dict 或 None')
        if top_k is not None and (isinstance(top_k, bool) or not isinstance(top_k, int)):
            raise RAGSearchError('top_k 必须为 int 或 None')
        if top_k is not None and top_k <= 0:
            raise RAGSearchError('top_k 必须为正整数')
        for name, v in (('include_raw', include_raw), ('include_numeric', include_numeric)):
            if v is not None and not isinstance(v, bool):
                raise RAGSearchError(f'{name} 必须为 bool 或 None')

        rows = self._hybrid_retriever().search(
            query if has_q else None,
            query_vector=query_vector if has_v else None,
            criteria=criteria, top_k=top_k, strategy=strategy,
            structured_mode=structured_mode,
            output_fields=list(QUERY_OUTPUT_FIELDS), candidate_k=candidate_k)
        out = self._citation_builder().build(
            rows, include_raw=include_raw, include_numeric=include_numeric)

        if out['results'] and self.cfg.get('INCLUDE_TEXT', True):
            texts = self._text_lookup().get_many(
                [r['admission_data_id'] for r in out['results']])
            for r in out['results']:
                r['text'] = texts.get(r['admission_data_id'])   # 缺失 → None，不编造

        return {**out, 'query': query if has_q else None}       # 原键只增不减

    def close(self):
        for attr in ('_hybrid', '_text'):
            obj = getattr(self, attr, None)
            if obj is not None:
                try:
                    obj.close()
                except Exception:
                    logger.debug('%s close 异常（忽略）', attr)
            setattr(self, attr, None)
        self._citation = None


_service = None


def get_search_service():
    """模块级单例（避免每请求重建 Milvus/BM25 连接）。"""
    global _service
    if _service is None:
        _service = RAGSearchService()
    return _service
