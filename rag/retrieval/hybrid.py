"""
三路召回融合 + 重排（M2-8）。

- 默认 RRF 纯秩融合（免疫三路量纲差异：cosine / BM25 原始分 / 结构化恒 1.0）；
  可选 'weighted'（dense/sparse 逐通道 min-max 归一后加权；🔴 归一化只在单次查询的
  候选集内进行，分数不可跨查询比较；结构化不参与打分）。
- 结构化模式：filter＝硬约束（经 StructuredRetriever.ids() 无截断全集做后置交集，
  D-C 决策：不做 criteria→Milvus expr / BM25 filter_expr 下推，避免语义漂移与漏召回）；
  boost＝作为第三秩列表并入 RRF；none＝不使用 criteria。
- rerank 钩子本期为 no-op（_rerank），未来扩展点：M4 评测期按需接入外部重排模型
  （禁止默认调用网络/LLM）。
- 输出每行：admission_data_id / score(融合分) / channels / scores(各通道原始分) /
  ranks(各通道 1-based 名次) / 按需 output_fields 标量（来源＝通道行自带标量，
  取不到落 ""——不编造）。不返回 text（属 M2-9/M2-10）。
- 确定性：排序键 (-融合分, admission_data_id)；同入参两次调用逐元素相等。
- 非法参数显式 HybridError（不静默）；空结果 []。
"""
import logging
import math

from django.conf import settings

from .bm25_client import BM25Retriever
from .sql_recall import CRITERIA_KEYS, SCALAR_KEYS, StructuredRetriever

logger = logging.getLogger(__name__)

STRATEGIES = {'rrf', 'weighted'}
STRUCTURED_MODES = {'filter', 'boost', 'none'}
CHANNEL_ORDER = ('dense', 'sparse', 'structured')   # channels 列表固定升序


class HybridError(RuntimeError):
    pass


class HybridRetriever:
    def __init__(self):
        self.cfg = settings.RAG_HYBRID_CONFIG
        self._dense = None      # 懒建、复用（close() 释放）
        self._sparse = None
        self._structured = StructuredRetriever()

    # ---------- 子通道懒建 ----------

    def _dense_store(self):
        if self._dense is None:
            from rag.vectorstore.milvus_client import MilvusVectorStore
            self._dense = MilvusVectorStore()
        return self._dense

    def _sparse_store(self):
        if self._sparse is None:
            self._sparse = BM25Retriever()
        return self._sparse

    # ---------- 入参校验（先校验后执行） ----------

    def _validate(self, query, query_vector, criteria, strategy, structured_mode,
                  top_k, candidate_k, output_fields):
        has_q = isinstance(query, str) and query.strip() != ''
        has_v = query_vector is not None
        if has_q == has_v:
            raise HybridError('query 与 query_vector 必须恰好提供一个')
        if has_q and not isinstance(query, str):
            raise HybridError('query 必须为 str')
        dim = settings.VECTOR_DB_CONFIG['DIM']
        if has_v:
            if not isinstance(query_vector, (list, tuple)) or len(query_vector) != dim:
                raise HybridError(f'query_vector 需为长度 {dim} 的数值序列')
            for x in query_vector:
                if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
                    raise HybridError('query_vector 含非数值/非有限元素')
        if criteria is not None:
            if not isinstance(criteria, dict):
                raise HybridError('criteria 必须为 dict 或 None')
            unknown = set(criteria) - CRITERIA_KEYS
            if unknown:
                raise HybridError(f'criteria 含未白名单键 {sorted(unknown)}（复用 M2-7 白名单）')
        strategy = strategy or self.cfg['STRATEGY']
        if strategy not in STRATEGIES:
            raise HybridError(f'strategy={strategy!r} 不在 {sorted(STRATEGIES)}')
        structured_mode = structured_mode or self.cfg['STRUCTURED_MODE']
        if structured_mode not in STRUCTURED_MODES:
            raise HybridError(f'structured_mode={structured_mode!r} 不在 {sorted(STRUCTURED_MODES)}')
        if structured_mode == 'none' and criteria:
            raise HybridError("structured_mode='none' 时 criteria 必须为空（行为：报错从严）")
        if output_fields is not None:
            unknown_out = set(output_fields) - SCALAR_KEYS
            if unknown_out:
                raise HybridError(f'output_fields 含未知标量键 {sorted(unknown_out)}')
        return strategy, structured_mode

    # ---------- 通道调用 ----------

    def _channel_rows(self, query, query_vector, criteria, strategy, structured_mode,
                      candidate_k, output_fields):
        dense_list = sparse_list = struct_list = None
        sid_set = None
        if query_vector is not None:
            vec = [float(x) for x in query_vector]
        else:
            from rag.embedding.qwen_provider import QwenDashscopeEmbedding
            vec = QwenDashscopeEmbedding().embed_texts([query.strip()])[0]

        dense_list = self._dense_store().search(
            vec, top_k=candidate_k, output_fields=output_fields or None)

        if query is not None:
            sparse_list = self._sparse_store().search(
                query, top_k=candidate_k, output_fields=output_fields or None)
        else:
            logger.info('query_vector 模式下无文本 query，稀疏通道跳过（回执口径）',
                        extra={'reason': 'query_vector only'})

        if criteria and structured_mode == 'filter':
            # P0-R1：admission_year 表示「参考数据年份」，不是业务筛选条件。库内无该年份数据时
            # （如考生 2026 届而库内只有 2023–2025），硬交集会把全部结果清零，表现为「未找到匹配」。
            # 🔴 只剔除这一个键：业务条件（科类/省份/专业/层次）无匹配时仍须如实返回 0 条。
            crit = criteria
            year = crit.get('admission_year')
            if year is not None and self._structured.count({'admission_year': year}) == 0:
                crit = {k: v for k, v in crit.items() if k != 'admission_year'}
                logger.warning('admission_year=%s 库内无任何数据，已从结构化条件中剔除（P0-R1）',
                               year, extra={'criteria': criteria})
            sid_set = set(self._structured.ids(crit)) if crit else None
        elif criteria and structured_mode == 'boost':
            struct_list = self._structured.search(
                criteria, limit=candidate_k, output_fields=output_fields or None, use_cache=True)
        return dense_list, sparse_list, struct_list, sid_set

    # ---------- 融合 ----------

    def _fuse(self, dense_list, sparse_list, struct_list, strategy,
              structured_mode, output_fields):
        lists = {'dense': dense_list or [], 'sparse': sparse_list or [], 'structured': struct_list or []}
        if strategy == 'weighted':
            lists['structured'] = []   # 结构化不参与打分（boost 仅对 rrf 生效为第三秩）
            w = self.cfg.get('WEIGHTS') or {}
            for ch in ('dense', 'sparse'):
                if ch not in w or isinstance(w[ch], bool) or not isinstance(w[ch], (int, float)) or w[ch] < 0:
                    raise HybridError(f'WEIGHTS[{ch!r}] 缺失或为负：{w!r}')

        docs = {}
        for ch in CHANNEL_ORDER:
            for rank, row in enumerate(lists[ch], start=1):
                d = docs.setdefault(row['admission_data_id'], {'scores': {}, 'ranks': {}, 'channels': set()})
                d['scores'][ch] = float(row['score'])
                d['ranks'][ch] = rank
                d['channels'].add(ch)
                if output_fields:
                    scal = d.setdefault('scalars', {})
                    for f in output_fields:
                        v = row.get(f)
                        if (f not in scal or scal[f] == '') and v not in (None, ''):
                            scal[f] = v

        if not docs:
            return []

        rows = []
        if strategy == 'rrf':
            K = float(self.cfg.get('RRF_K', 60))
            for aid, d in docs.items():
                fused = sum(1.0 / (K + d['ranks'][ch]) for ch in d['channels'])
                rows.append((aid, fused, d))
        else:
            norms = {}
            for ch in ('dense', 'sparse'):
                scores = [d['scores'][ch] for d in docs.values() if ch in d['scores']]
                if scores:
                    lo, hi = min(scores), max(scores)
                    for d in docs.values():
                        if ch in d['scores']:
                            norms[(id(d), ch)] = 1.0 if hi == lo else (d['scores'][ch] - lo) / (hi - lo)
            w = self.cfg['WEIGHTS']
            for aid, d in docs.items():
                fused = sum(float(w.get(ch, 0.0)) * norms.get((id(d), ch), 0.0)
                            for ch in ('dense', 'sparse') if ch in d['scores'])
                rows.append((aid, fused, d))

        rows.sort(key=lambda x: (-x[1], x[0]))
        out = []
        for aid, fused, d in rows:
            item = {
                'admission_data_id': int(aid),
                'score': float(fused),
                'channels': [ch for ch in CHANNEL_ORDER if ch in d['channels']],
                'scores': {ch: d['scores'].get(ch) for ch in CHANNEL_ORDER},
                'ranks': {ch: d['ranks'].get(ch) for ch in CHANNEL_ORDER},
            }
            if output_fields:
                for f in output_fields:
                    item[f] = d.get('scalars', {}).get(f, '')
            out.append(item)
        return out

    # ---------- 重排钩子（未来扩展点；本期 no-op，禁止默认调用网络/LLM） ----------

    def _rerank(self, rows):
        return rows

    # ---------- 主入口 ----------

    def search(self, query=None, *, query_vector=None, criteria=None, top_k=None,
               strategy=None, structured_mode=None, output_fields=None, candidate_k=None):
        strategy, structured_mode = self._validate(
            query, query_vector, criteria, strategy, structured_mode,
            top_k, candidate_k, output_fields)

        if top_k is None:
            top_k = int(self.cfg['DEFAULT_TOP_K'])
        top_k = int(top_k)
        if top_k <= 0:
            return []
        if top_k > int(self.cfg['MAX_TOP_K']):
            logger.warning('top_k=%s 超 MAX_TOP_K=%s，已截断', top_k, self.cfg['MAX_TOP_K'])
            top_k = int(self.cfg['MAX_TOP_K'])
        if candidate_k is None:
            candidate_k = int(self.cfg['CANDIDATE_K'])
        candidate_k = int(candidate_k)
        if candidate_k <= 0:
            raise HybridError('candidate_k 必须为正整数')
        if candidate_k > int(self.cfg['MAX_CANDIDATE_K']):
            logger.warning('candidate_k=%s 超 MAX_CANDIDATE_K=%s，已截断',
                           candidate_k, self.cfg['MAX_CANDIDATE_K'])
            candidate_k = int(self.cfg['MAX_CANDIDATE_K'])

        dense_list, sparse_list, struct_list, sid_set = self._channel_rows(
            query, query_vector, criteria, strategy, structured_mode, candidate_k, output_fields)

        rows = self._fuse(dense_list, sparse_list, struct_list, strategy,
                          structured_mode, output_fields)
        if structured_mode == 'filter' and criteria and sid_set is not None:
            rows = [r for r in rows if r['admission_data_id'] in sid_set]   # 后置硬约束（ids 无截断）
        rows = self._rerank(rows)
        return rows[:top_k]

    def close(self):
        for attr in ('_dense', '_sparse'):
            obj = getattr(self, attr, None)
            if obj is not None:
                try:
                    obj.close()
                except Exception:
                    logger.debug('%s close 异常（忽略）', attr)
            setattr(self, attr, None)
