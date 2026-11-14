"""
BM25 关键词召回通道（M2-6）：jieba 分词 + rank_bm25(BM25Okapi)。

返回结构与 MilvusVectorStore.search() 对齐：
  [{'admission_data_id': int, 'score': float, <output_fields 标量...>}, ...]
score = BM25 原始分（≥0，上不封顶）——🔴 与 dense cosine 相似度尺度不同、【不可跨通道直接比较】，
跨通道归一化/融合由 M2-8 负责。
"""
import json
import logging
import pickle
from pathlib import Path

from django.conf import settings

from .tokenizer import tokenize

logger = logging.getLogger(__name__)

# 可过滤标量集合：与 M2-5 Milvus 标量字段同集（filter 5 + display 5）
FILTERABLE_KEYS = frozenset((
    'admission_year', 'exam_type', 'candidate_type', 'target_region', 'admission_major_code',
    'university_name', 'major_name', 'major_direction', 'candidate_type_display', 'project_name',
))
EXPECTED_TOKENIZER = 'jieba-search'


class BM25Error(RuntimeError):
    pass


def _scalar_match(actual, expected):
    if isinstance(expected, int) and not isinstance(expected, bool):
        try:
            return int(actual) == expected
        except (TypeError, ValueError):
            return False
    return str(actual) == str(expected)


class BM25Retriever:
    def __init__(self, index_path=None):
        cfg = settings.RAG_BM25_CONFIG
        self.index_dir = Path(cfg['INDEX_DIR'])
        self.meta_path = self.index_dir / 'bm25_meta.json'
        self.k1 = cfg.get('K1', 1.5)
        self.b = cfg.get('B', 0.75)
        self.default_top_k = cfg.get('TOP_K', 10)
        self._explicit = Path(index_path) if index_path else None
        self._bm25 = None
        self._payload = None
        self._loaded = False

    # ---------- 加载 ----------

    def _resolve_index_file(self):
        if self._explicit:
            if not self._explicit.exists():
                raise BM25Error(f'指定索引文件不存在：{self._explicit}（不静默返回空，请先 build_bm25_index）')
            return self._explicit
        if not self.meta_path.exists():
            raise BM25Error(f'索引元数据缺失：{self.meta_path}，请先运行 build_bm25_index')
        try:
            meta = json.loads(self.meta_path.read_text(encoding='utf-8'))
        except Exception as e:
            raise BM25Error(f'索引元数据损坏 {self.meta_path}: {e}') from e
        p = self.index_dir / meta['index_file']
        if not p.exists():
            raise BM25Error(f'索引文件缺失：{p}，请先运行 build_bm25_index')
        return p

    def _ensure_loaded(self):
        if self._loaded:
            return
        path = self._resolve_index_file()
        try:
            with open(path, 'rb') as f:
                payload = pickle.load(f)
        except BM25Error:
            raise
        except Exception as e:
            raise BM25Error(f'索引读取失败/损坏 {path}: {e}') from e
        for k in ('doc_ids', 'tokens', 'scalars', 'doc_count'):
            if k not in payload:
                raise BM25Error(f'索引缺少必要字段：{k}')
        if payload.get('tokenizer') not in (None, EXPECTED_TOKENIZER):
            raise BM25Error(f"索引分词器不匹配：{payload.get('tokenizer')} != {EXPECTED_TOKENIZER}")
        try:
            from rank_bm25 import BM25Okapi
        except ImportError as e:
            raise BM25Error('rank_bm25 未安装（pip install -U "rank_bm25==0.2.2"）') from e
        self._bm25 = BM25Okapi(payload['tokens'],
                               k1=float(payload.get('k1', self.k1)),
                               b=float(payload.get('b', self.b)))
        self._payload = payload
        self._loaded = True
        logger.info('BM25 索引加载完成', extra={'index_file': str(path), 'doc_count': payload['doc_count']})

    # ---------- 检索 ----------

    def count(self):
        self._ensure_loaded()
        return int(self._payload['doc_count'])

    def search(self, query, top_k=None, filter_expr=None, output_fields=None):
        """
        BM25 top-k 关键词召回。
        - 仅返回 score>0 的候选（BM25 语义：零分即与 query 无匹配）；空 query/零命中 -> []。
        - filter_expr：dict（AND 语义），键限 FILTERABLE_KEYS，未知键【显式抛 BM25Error】
          （行为选择已按提示词 §八 要求在回执写明：报错而非忽略）。
        - output_fields：与 Milvus 语义一致——传入才附带标量字段；text 全文不返回（回查属 M2-10）。
        - score 为 BM25 原始分，与 dense cosine 不可直接比较（M2-8 负责归一化融合）。
        确定性：得分同值按 admission_data_id 升序，同输入必同输出。
        """
        self._ensure_loaded()
        k = int(self.default_top_k if top_k is None else top_k)
        if k <= 0:
            return []
        q_tokens = tokenize(query)
        if not q_tokens:
            return []
        if filter_expr is not None:
            if not isinstance(filter_expr, dict):
                raise BM25Error('filter_expr 必须为 dict（AND 语义）或 None')
            unknown = set(filter_expr) - FILTERABLE_KEYS
            if unknown:
                raise BM25Error(f'filter_expr 含未知键 {sorted(unknown)}（可过滤键见 FILTERABLE_KEYS）')
        scores = self._bm25.get_scores(q_tokens)
        ids = self._payload['doc_ids']
        scalars = self._payload['scalars']
        hits = []
        for i, sc in enumerate(scores):
            if sc <= 0:
                continue
            row_scalars = scalars[i]
            if filter_expr and not all(_scalar_match(row_scalars.get(key), val)
                                       for key, val in filter_expr.items()):
                continue
            item = {'admission_data_id': int(ids[i]), 'score': float(sc)}
            if output_fields:
                unknown_out = set(output_fields) - FILTERABLE_KEYS
                if unknown_out:  # M2-6-OC-3（M2-8 §6.2 PM 裁决）：未知标量键报错从严，与 M2-7 对齐
                    raise BM25Error(f'output_fields 含未知标量键 {sorted(unknown_out)}')
                for f in output_fields:
                    item[f] = row_scalars.get(f)
            hits.append(item)
        hits.sort(key=lambda x: (-x['score'], x['admission_data_id']))
        return hits[:k]

    def scores_within(self, query, ids, output_fields=None):
        """在给定 id 集合内返回 BM25 分数（集合内重排专用）；score<=0 不返回。

        与 search() 的差别：不做 top-k 截断，给出集合内的完整秩列表；
        打分仍对全库算一次再按 id 集合筛选（不按集合重算 IDF，保证与单路召回同一口径）。
        """
        self._ensure_loaded()
        if not isinstance(query, str) or query.strip() == '':
            return []
        q_tokens = tokenize(query)
        if not q_tokens:
            return []
        if output_fields:
            unknown_out = set(output_fields) - FILTERABLE_KEYS
            if unknown_out:
                raise BM25Error(f'output_fields 含未知标量键 {sorted(unknown_out)}')
        wanted = set(int(i) for i in ids)
        if not wanted:
            return []
        scores = self._bm25.get_scores(q_tokens)
        doc_ids = self._payload['doc_ids']
        scalars = self._payload['scalars']
        hits = []
        for i, sc in enumerate(scores):
            if sc <= 0:
                continue
            aid = int(doc_ids[i])
            if aid not in wanted:
                continue
            item = {'admission_data_id': aid, 'score': float(sc)}
            if output_fields:
                for f in output_fields:
                    item[f] = scalars[i].get(f)
            hits.append(item)
        hits.sort(key=lambda x: (-x['score'], x['admission_data_id']))
        return hits

    def close(self):
        self._bm25 = None
        self._payload = None
        self._loaded = False
