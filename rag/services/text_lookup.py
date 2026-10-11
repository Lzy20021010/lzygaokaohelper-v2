"""语料原文（text）只读查表（M2-10）。

- 语料文件定位优先级：显式 corpus_file > rag_index/bm25_meta.json['corpus_file']（与 BM25 索引同源）
  > CORPUS_DIR 下最新 admission_corpus_YYYYMMDD.jsonl（+ warning）。找不到 → TextLookupError（不静默）。
- 惰性加载：首次查询时读 JSONL 建 {admission_data_id: text} 内存映射。
- 只读：不写任何文件/库；text 缺失或空白 → None（绝不编造）。
- 确定性：同一 id 多次查询结果相同。
"""
import json
import logging
import re
from pathlib import Path

from django.conf import settings

logger = logging.getLogger(__name__)

_CORPUS_RE = re.compile(r'admission_corpus_\d{8}\.jsonl')


class TextLookupError(RuntimeError):
    pass


class TextLookup:
    def __init__(self, corpus_file=None):
        self.cfg = settings.RAG_SEARCH_CONFIG
        self._corpus_file = Path(corpus_file) if corpus_file else None
        self._map = None

    def _resolve_corpus_file(self):
        if self._corpus_file:
            if not self._corpus_file.exists():
                raise TextLookupError(f'指定语料文件不存在：{self._corpus_file}')
            return self._corpus_file
        corpus_dir = Path(self.cfg['CORPUS_DIR'])
        meta = Path(self.cfg['INDEX_DIR']) / 'bm25_meta.json'
        if meta.exists():
            try:
                name = json.loads(meta.read_text(encoding='utf-8')).get('corpus_file')
            except Exception as e:
                logger.warning('bm25_meta.json 解析失败，回退 glob：%s', e)
                name = None
            if name:
                cand = corpus_dir / name
                if cand.exists():
                    return cand
                logger.warning('bm25_meta.corpus_file=%s 不存在，回退 glob 最新', name)
        cands = [f for f in corpus_dir.glob('admission_corpus_*.jsonl') if _CORPUS_RE.fullmatch(f.name)]
        if not cands:
            raise TextLookupError('未找到语料文件（admission_corpus_YYYYMMDD.jsonl）')
        latest = max(cands, key=lambda f: f.stat().st_mtime)
        logger.warning('语料未经 bm25_meta 锚定，按 mtime 取最新：%s', latest.name)
        return latest

    def _ensure_loaded(self):
        if self._map is not None:
            return
        path = self._resolve_corpus_file()
        m = {}
        with open(path, encoding='utf-8') as f:
            for ln, line in enumerate(f, start=1):
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = json.loads(line)
                except Exception as e:
                    raise TextLookupError(f'语料第 {ln} 行 JSON 解析失败：{e}') from e
                aid = rec.get('admission_data_id')
                if isinstance(aid, bool) or not isinstance(aid, int):
                    raise TextLookupError(f'语料第 {ln} 行 admission_data_id 非 int：{aid!r}')
                t = rec.get('text')
                m[aid] = t if isinstance(t, str) and t.strip() != '' else None
        self._map = m
        logger.info('TextLookup 语料载入完成', extra={'file': path.name, 'entries': len(m)})

    def get(self, admission_data_id):
        if isinstance(admission_data_id, bool) or not isinstance(admission_data_id, int):
            raise TextLookupError('admission_data_id 必须为 int')
        if admission_data_id <= 0:
            raise TextLookupError('admission_data_id 必须为正整数')
        self._ensure_loaded()
        return self._map.get(admission_data_id)

    def get_many(self, ids):
        if isinstance(ids, (str, bytes)) or not hasattr(ids, '__iter__'):
            raise TextLookupError('get_many 入参须为可迭代 int 集合')
        for i in ids:
            if isinstance(i, bool) or not isinstance(i, int) or i <= 0:
                raise TextLookupError(f'get_many 含非法 id：{i!r}')
        self._ensure_loaded()
        return {i: self._map.get(i) for i in ids}

    def count(self):
        self._ensure_loaded()
        return len(self._map)

    def close(self):
        self._map = None
