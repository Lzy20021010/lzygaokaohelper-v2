"""目标集合内重排：在给定候选集合内按相关性排序（T41 第四层）。

为什么需要：结构化条件（分数区间等）与检索通道的后置交集，真实召回上限 =
「候选池并集 U × 目标集合选择率」。实测 U ≈ 98–100（dense 50 + sparse 50 几乎不重叠），
选择率低时数学上凑不到目标条数——调大单路候选深度也不行（要 20 条需深度约 473，硬上限 200）。

做法：目标集合 S 规模可承受时，不再依赖单路 top-k，而是直接在 S 内排序：
  dense 路  ← 本地向量（mmap 读 npy，只取 S 对应行）× query 向量，余弦
  sparse 路 ← BM25 全库打分后只保留 S 内 id
两路各自成秩列表交给融合层做 RRF，结果精确而非取样。

不选「Milvus `filter='id in [...]'`」的原因：长表达式在 Lite 版无性能保证，
且 Lite 单进程独占，本地 npy 路径零锁冲突、零网络调用。

只读。进程内缓存 mmap 与反查表，指纹（npy / id_map 的 size+mtime）变化时重载。
"""
import json
import logging
from pathlib import Path

import numpy as np
from django.conf import settings

logger = logging.getLogger(__name__)


class LocalRerankError(RuntimeError):
    pass


class LocalVectorIndex:
    """按 admission_data_id 取向量、在给定 id 集合内算余弦相似度。"""

    CHUNK = 8192          # 分块取向量：内存恒定（8192×1024 float32 ≈ 32 MB），与集合规模无关

    def __init__(self, npy_path=None, id_map_path=None):
        cfg = settings.RAG_HYBRID_CONFIG
        index_dir = Path(settings.RAG_BM25_CONFIG['INDEX_DIR'])
        self.npy_path = Path(npy_path or cfg.get('EMBEDDING_NPY')
                             or index_dir / 'embeddings_qwen37_1024.npy')
        self.id_map_path = Path(id_map_path or cfg.get('ID_MAP')
                                or index_dir / 'id_map.json')
        self._mat = None
        self._id_to_row = None
        self._fingerprint = None

    # ---------- 加载 ----------

    def _stat_fingerprint(self):
        try:
            a = self.npy_path.stat()
            b = self.id_map_path.stat()
        except OSError:
            return None
        return (a.st_size, a.st_mtime_ns, b.st_size, b.st_mtime_ns)

    def _ensure_loaded(self):
        fp = self._stat_fingerprint()
        if self._mat is not None and fp is not None and fp == self._fingerprint:
            return
        if not self.npy_path.exists():
            raise LocalRerankError(f'向量文件缺失：{self.npy_path}（请先运行 embed_corpus）')
        if not self.id_map_path.exists():
            raise LocalRerankError(f'id 映射缺失：{self.id_map_path}（请先运行 embed_corpus）')
        try:
            mat = np.load(self.npy_path, mmap_mode='r')
            id_map = json.loads(self.id_map_path.read_text(encoding='utf-8'))
        except Exception as e:
            raise LocalRerankError(f'向量产物读取失败：{e}') from e
        if mat.ndim != 2 or mat.shape[0] != len(id_map):
            raise LocalRerankError(
                f'向量与 id 映射行数不一致：npy {getattr(mat, "shape", None)} / id_map {len(id_map)}')
        self._mat = mat
        self._id_to_row = {int(v): int(k) for k, v in id_map.items()}
        self._fingerprint = fp
        # 语料向量在生成时已归一化；抽查若干行确认，确认后跳过逐块归一化（省一半点积前开销）
        probe = np.asarray(mat[::max(1, mat.shape[0] // 8)][:8], dtype=np.float32)
        norms = np.linalg.norm(probe, axis=1)
        self._rows_unit = bool(norms.size and np.all(np.abs(norms - 1.0) < 1e-3))
        logger.info('本地向量索引就绪',
                    extra={'npy': str(self.npy_path), 'rows': int(mat.shape[0]),
                           'rows_unit': self._rows_unit})

    # ---------- 检索 ----------

    def search_within(self, vector, ids, top_k=None):
        """在 ids 内按余弦相似度排序；返回 [{'admission_data_id', 'score'}, ...]。

        - 向量按行取用后归一化，避免 npy 与 query 两侧范数差异影响排序；
        - ids 中不在语料内的（挂空专业等）跳过并计一次 warning，不编造分数；
        - 确定性：按 (-cos, id) 排序，同入参必同输出。
        """
        self._ensure_loaded()
        vec = np.asarray(vector, dtype=np.float32).reshape(-1)
        if vec.shape[0] != int(self._mat.shape[1]):
            raise LocalRerankError(f'query 向量维度 {vec.shape[0]} 与索引 {self._mat.shape[1]} 不一致')
        norm = float(np.linalg.norm(vec))
        if norm <= 0:
            raise LocalRerankError('query 向量为零向量，无法计算相似度')
        vec = vec / norm

        rows, keeps = [], []
        for aid in ids:
            row = self._id_to_row.get(int(aid))
            if row is None:
                continue
            rows.append(row)
            keeps.append(int(aid))
        missing = len(ids) - len(keeps)
        if missing:
            logger.warning('目标集合内有 %s 条不在向量语料中（挂空专业等），已跳过', missing)
        if not rows:
            return []

        scores = np.empty(len(rows), dtype=np.float32)
        for start in range(0, len(rows), self.CHUNK):
            seg = rows[start:start + self.CHUNK]
            block = np.asarray(self._mat[seg], dtype=np.float32)
            if not self._rows_unit:      # 语料向量非单位向量时才逐块归一化
                block = block / np.maximum(np.linalg.norm(block, axis=1, keepdims=True), 1e-12)
            scores[start:start + len(seg)] = block @ vec

        order = np.lexsort((np.asarray(keeps, dtype=np.int64), -scores))
        k = len(order) if top_k is None else min(int(top_k), len(order))
        return [{'admission_data_id': int(keeps[i]), 'score': float(scores[i])}
                for i in order[:k]]

    def close(self):
        self._mat = None
        self._id_to_row = None
        self._fingerprint = None
