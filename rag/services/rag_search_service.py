"""RAG 检索服务层（M2-10）：三路召回 → 融合 → 溯源 → 语料原文。

- 串联：HybridRetriever.search → CitationBuilder.build → TextLookup（text 组装）。
- output_fields 恒定 = CITATION_FIELDS 去掉锚点（非锚点 5 键）——从契约派生，规避 M2-9-OC-2。
- search(query 与 query_vector 恰一)：HTTP 层只走 query；query_vector 仅供离线/内部自测。
- 每请求成本（已知、本期不优化）：1 次 embedding（文本路）+ 三路候选召回 + 恒批量 DB 回查 + text 内存查表。
- student_id 非空时给每条结果补 ref_rank / ref_score（与候选池同一折算基准；算不出则 None，不编造）。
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
               include_raw=None, include_numeric=None, student_id=None):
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
        if student_id is not None and (isinstance(student_id, bool)
                                       or not isinstance(student_id, int) or student_id <= 0):
            raise RAGSearchError('student_id 必须为正整数或 None')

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

        if student_id is not None and out['results']:
            self._attach_ref(out['results'], student_id)

        return {**out, 'query': query if has_q else None}       # 原键只增不减

    # ---------- 参考位次 / 参考分（与候选池完全同一折算基准） ----------

    def _attach_ref(self, results, student_id):
        """给每条结果补 `ref_rank` / `ref_score`（命中行的招生专业组按「参考年 → 当年」折算）。

        口径与候选池 `core_data/views/rankapi.py` 一致：
        `ref_rank = calc_ref_rank(参考年投档位次, 考生位次, exam_type, candidate_type, data_year)`，
        `ref_score = calc_ref_score(ref_rank, exam_type, candidate_type, data_year)`。
        🔴 参考年 = data_year − 1；data_year 取考生届次年，库内无该年则退库内最新年。
        🔴 算不出（VE / 无分段表 / 参考年无该专业组 / 类别与考生不一致）⇒ 两键均 None，不编造。
        🔴 同时补 `suggest_band`（四档），口径与候选池 `core_data/views/rankapi.py` 完全一致：
           有考生位次且该行有投档位次 ⇒ 用位次比；否则用「考生分 − 行最低分」。算不出 ⇒ None。
        """
        from core_data.models import AdmissionCode, AdmissionMajorCode
        from core_data.services.ref_data import calc_ref_rank, calc_ref_score, load_year_data
        from core_data.services.band import DEFAULT_RANK_WINDOW, DEFAULT_SCORE_WINDOW, band_of
        from workflow.models import Student

        student = (Student.objects.filter(pk=student_id)
                   .only('id', 'exam_type', 'candidate_type', 'rank', 'score', 'admission_year')
                   .first())
        if student is None:
            raise RAGSearchError(f'student_id={student_id} 不存在')
        try:
            student_rank = int(float(str(student.rank).strip()))
        except (TypeError, ValueError):
            student_rank = None
        exam_type = (student.exam_type or '').strip()
        cand_type = (student.candidate_type or '').strip()
        try:
            student_score = float(str(student.score).strip())
        except (TypeError, ValueError):
            student_score = None
        years = set(AdmissionCode.objects.values_list('admission_year', flat=True).distinct())
        data_year = None
        if years:
            data_year = student.admission_year if student.admission_year in years else max(years)

        am_ids = {(r.get('source') or {}).get('admission_major_id') for r in results}
        am_ids = {i for i in am_ids if isinstance(i, int) and not isinstance(i, bool)}
        ams = {m.id: m for m in AdmissionMajorCode.objects
               .select_related('admission_code').filter(id__in=am_ids)}

        for r in results:
            ref_rank = ref_score = suggest_band = None
            am = ams.get((r.get('source') or {}).get('admission_major_id'))
            if (am is not None and data_year is not None
                    and (am.candidate_type or '').strip() == cand_type):
                prev = load_year_data(am, data_year - 1)
                if prev is not None:
                    ref_rank = calc_ref_rank(prev['admission_rank'], student_rank,
                                             exam_type, cand_type, data_year)
                    ref_score = calc_ref_score(ref_rank, exam_type, cand_type, data_year)
                # 档位：与候选池 rankapi 同一口径（先位次后分数，半开区间判定）
                cur = load_year_data(am, data_year)
                if cur is not None:
                    if student_rank:
                        row_rank = cur.get('admission_rank')
                        if row_rank:
                            ratio = round(float(row_rank) / float(student_rank), 6)
                            suggest_band = band_of(ratio, DEFAULT_RANK_WINDOW)
                    if suggest_band is None and student_score is not None:
                        low = cur.get('lowest_score')
                        if low is not None:
                            gap = round(float(student_score) - float(low), 6)
                            suggest_band = band_of(gap, DEFAULT_SCORE_WINDOW)
            r['ref_rank'] = ref_rank
            r['ref_score'] = ref_score
            r['suggest_band'] = suggest_band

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
