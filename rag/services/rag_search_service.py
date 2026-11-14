"""RAG 检索服务层（M2-10）：三路召回 → 融合 → 溯源 → 语料原文。

- 串联：HybridRetriever.search → CitationBuilder.build → TextLookup（text 组装）。
- output_fields 恒定 = CITATION_FIELDS 去掉锚点（非锚点 5 键）——从契约派生，规避 M2-9-OC-2。
- search(query 与 query_vector 恰一)：HTTP 层只走 query；query_vector 仅供离线/内部自测。
- 每请求成本（已知、本期不优化）：1 次 embedding（文本路）+ 三路候选召回 + 恒批量 DB 回查 + text 内存查表。
- student_id 非空时给每条结果补 ref_rank / ref_score（与候选池同一折算基准；算不出则 None，不编造）。
- 请求文本里的分数区间由 query_parser 抠出后并入 criteria（调用方显式传入的条件优先），
  统一落在参考年「考生届年 − 1」；响应回带 parsed，便于区分「没提分数」与「提了但没给区间」。
- 响应回带 coverage（full=集合内精确重排 / sampled=单路候选深度受限）与
  total_matched（满足条件的总行数），供前端如实说明「共 N 条符合条件，显示前 M 条」。
- 只读；确定性；非法参数 RAGSearchError（不静默）。
"""
import logging

from django.conf import settings

from rag.contracts.metadata import CITATION_FIELDS
from rag.retrieval import HybridRetriever, CitationBuilder

from .query_parser import parse_query_criteria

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

        criteria, parsed = self._apply_query_parse(
            query if has_q else None, criteria, student_id)

        want = top_k if top_k is not None else int(self.cfg.get('DEFAULT_TOP_K', 10))
        rows, meta = self._hybrid_retriever().search_with_meta(
            query if has_q else None,
            query_vector=query_vector if has_v else None,
            criteria=criteria, top_k=self._fetch_size(want, criteria), strategy=strategy,
            structured_mode=structured_mode,
            output_fields=list(QUERY_OUTPUT_FIELDS), candidate_k=candidate_k)
        if self._has_ref_range(criteria):
            rows = self._converge_ref(rows, criteria)[:want]
        out = self._citation_builder().build(
            rows, include_raw=include_raw, include_numeric=include_numeric)

        if out['results'] and self.cfg.get('INCLUDE_TEXT', True):
            texts = self._text_lookup().get_many(
                [r['admission_data_id'] for r in out['results']])
            for r in out['results']:
                r['text'] = texts.get(r['admission_data_id'])   # 缺失 → None，不编造

        if student_id is not None and out['results']:
            self._attach_ref(out['results'], student_id)

        # 原键只增不减：parsed 让调用方能区分「没提分数」与「提了但没给区间」；
        # coverage 标明本次是否做了集合内精确重排，total_matched 是满足条件的总行数
        return {**out, 'query': query if has_q else None, 'parsed': parsed,
                'coverage': meta.get('coverage'), 'total_matched': meta.get('set_size')}

    # ---------- 参考分区间：多取一批再逐行精算收敛 ----------

    @staticmethod
    def _has_ref_range(criteria):
        return bool(criteria) and (criteria.get('ref_score_min') is not None
                                   or criteria.get('ref_score_max') is not None)

    def _fetch_size(self, want, criteria):
        """参考分区间走「SQL 预筛（外扩 1 个位次）+ 逐行精算收敛」，会剔除少量边界行，
        故先多取一批，保证收敛后仍能凑够目标条数。"""
        if not self._has_ref_range(criteria):
            return want
        max_top = int(self.cfg.get('MAX_TOP_K', 100))
        return min(want + 20, max_top) if want < max_top else want

    def _converge_ref(self, rows, criteria):
        """逐行精算 ref_score，剔除 SQL 外扩带来的边界行；算不出的一律剔除（不编造）。"""
        from core_data.models import AdmissionData

        from rag.retrieval.score_band import ref_score_of

        s_min = criteria.get('ref_score_min')
        s_max = criteria.get('ref_score_max')
        ids = [int(r['admission_data_id']) for r in rows]
        ranks = dict(AdmissionData.objects.filter(id__in=ids)
                     .values_list('id', 'admission_rank'))
        exam_type = criteria.get('exam_type') or 'GK'
        ctype = criteria.get('candidate_type')
        data_year = int(criteria['admission_year']) + 1
        kept = []
        for r in rows:
            score = ref_score_of(ranks.get(int(r['admission_data_id'])),
                                 exam_type, ctype, data_year)
            if score is None:
                continue
            if s_min is not None and score < float(s_min):
                continue
            if s_max is not None and score > float(s_max):
                continue
            kept.append(r)
        return kept

    # ---------- 文本条件解析（T41） ----------

    @staticmethod
    def _library_years():
        from core_data.models import AdmissionCode
        return set(AdmissionCode.objects.values_list('admission_year', flat=True).distinct())

    @staticmethod
    def _student_brief(student_id):
        """取解析所需的考生属性与届年；届年不在库内则退库内最新年（与 _attach_ref 同口径）。"""
        from workflow.models import Student
        st = (Student.objects.filter(pk=student_id)
              .only('id', 'exam_type', 'candidate_type', 'admission_year').first())
        if st is None:
            raise RAGSearchError(f'student_id={student_id} 不存在')
        years = RAGSearchService._library_years()
        data_year = st.admission_year if st.admission_year in years else (
            max(years) if years else None)
        return {'exam_type': (st.exam_type or '').strip(),
                'candidate_type': (st.candidate_type or '').strip(),
                'data_year': data_year}

    def _apply_query_parse(self, query, criteria, student_id):
        """把文本里的分数条件合并进 criteria，返回 (criteria, parsed)。

        - 只补空缺：前端显式传入的 criteria 优先，冲突记 warning 以后端不覆盖前端为准。
        - 分数区间一律绑定参考年 = 考生届年 − 1，与 UI「{y−1} 年录取数据」同一口径；
          不绑年会混入其它年份分数落在区间内的行（实测跨年同专业极差中位 21 分）。
        - 参考分（b 组）只对普通高考成立：源码里 `ref_data` 对非 GK 恒返回 None。
        """
        crit = dict(criteria or {})
        parsed = parse_query_criteria(query)
        info = {'basis': parsed['basis'], 'pattern': parsed['pattern'],
                'score_seen': parsed['score_seen'], 'applied': False}
        new = parsed['criteria']
        if not new:
            return crit, info

        student = self._student_brief(student_id) if student_id else {}
        exam_type = student.get('exam_type') or crit.get('exam_type')
        if parsed['basis'] == 'b':
            if exam_type != 'GK':
                raise RAGSearchError('当年参考分只对普通高考考生成立（本次未按参考分筛选）')
            cand = student.get('candidate_type') or crit.get('candidate_type')
            if not cand:
                raise RAGSearchError('缺少考生科类，无法按当年参考分筛选')
            crit.setdefault('candidate_type', cand)
            crit.setdefault('exam_type', 'GK')

        data_year = student.get('data_year')
        if data_year is None:
            years = self._library_years()
            data_year = max(years) if years else None
        if data_year is None:
            raise RAGSearchError('库内没有任何招生数据，无法确定参考年份')
        ref_year = int(data_year) - 1
        if 'admission_year' in crit and crit['admission_year'] != ref_year:
            logger.warning('显式 admission_year 与参考年份不一致，以调用方为准',
                           extra={'explicit': crit['admission_year'], 'ref_year': ref_year})
        else:
            crit['admission_year'] = ref_year

        added = []
        for key, value in new.items():
            if key in crit:
                try:
                    same = float(crit[key]) == float(value)
                except (TypeError, ValueError):
                    same = False
                if not same:
                    logger.warning('文本解析出的分数条件与显式 criteria 冲突，以调用方为准',
                                   extra={'key': key, 'parsed': value, 'explicit': crit[key]})
                continue
            crit[key] = value
            added.append(key)
        info['applied'] = bool(added)
        return crit, info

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
        from core_data.models import AdmissionMajorCode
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
        years = self._library_years()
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
                    ref_rank = calc_ref_rank(prev['admission_rank'],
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
