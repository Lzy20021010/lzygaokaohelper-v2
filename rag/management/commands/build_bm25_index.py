"""build_bm25_index —— BM25 倒排/正排索引构建（M2-6）。只读语料，产物写 rag_index/（gitignore）。"""
import hashlib
import json
import os
import pickle
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from rag.retrieval.tokenizer import tokenize
from rag.vectorstore.milvus_client import _VARCHAR_FIELDS, _INT_FIELDS  # 标量口径与 M2-5 同集（仅复用常量，不触 Milvus 连接）

DOC_ID_KEY = 'admission_data_id'


class Command(BaseCommand):
    help = '对语料 JSONL 构建 BM25 索引（jieba 搜索分词 + rank_bm25），产物 bm25_<date>.pkl + bm25_meta.json'

    def add_arguments(self, parser):
        parser.add_argument('--corpus', type=str, default=None, help='语料 JSONL（默认取 CORPUS_DIR 最新纯日期全量文件）')
        parser.add_argument('--limit', type=int, default=None, help='仅前 N 条（调试用）')
        parser.add_argument('--drop', action='store_true', help='清理旧 bm25_* 产物')
        parser.add_argument('--progress-every', type=int, default=5000)

    def _default_corpus(self):
        base = Path(settings.RAG_BM25_CONFIG['CORPUS_DIR'])
        cands = sorted(base.glob('admission_corpus_*.jsonl'))
        full = [f for f in cands if re.fullmatch(r'admission_corpus_\d{8}\.jsonl', f.name)]
        if not full:
            raise CommandError('未找到全量语料（admission_corpus_YYYYMMDD.jsonl）')
        return full[-1]

    def _norm_scalars(self, meta):
        row = {}
        for f in _VARCHAR_FIELDS:
            v = meta.get(f)
            row[f] = str(v).strip() if v is not None and str(v).strip() != '' else ''
        for f in _INT_FIELDS:
            v = meta.get(f)
            row[f] = int(v) if isinstance(v, int) and not isinstance(v, bool) else 0
        return row

    def handle(self, *args, **opts):
        t0 = time.time()
        cfg = settings.RAG_BM25_CONFIG
        corpus = Path(opts['corpus']) if opts['corpus'] else self._default_corpus()
        if not corpus.exists():
            raise CommandError(f'语料不存在：{corpus}')
        out_dir = Path(cfg['INDEX_DIR'])
        out_dir.mkdir(parents=True, exist_ok=True)

        if opts['drop']:
            removed = []
            for f in out_dir.glob('bm25_*'):
                f.unlink()
                removed.append(f.name)
            self.stdout.write(f'清理旧产物: {removed}')

        sha = hashlib.sha256(corpus.read_bytes()).hexdigest()
        doc_ids, tokens, scalars = [], [], []
        limit = opts['limit']
        with open(corpus, encoding='utf-8') as f:
            for line in f:
                if limit and len(doc_ids) >= limit:
                    break
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                meta = rec['metadata']
                doc_ids.append(int(rec[DOC_ID_KEY]))
                tokens.append(tokenize(rec['text']))
                scalars.append(self._norm_scalars(meta))
                if len(doc_ids) % opts['progress_every'] == 0:
                    self.stdout.write(f'  分词进度 {len(doc_ids)}')

        n = len(doc_ids)
        if not limit and n != 23844:
            raise CommandError(f'语料行数断言失败：{n} != 23844（全量模式）')
        assert n == len(tokens) == len(scalars)

        payload = {
            'doc_ids': doc_ids,
            'tokens': tokens,
            'scalars': scalars,
            'k1': float(cfg['K1']),
            'b': float(cfg['B']),
            'tokenizer': cfg['TOKENIZER'],
            'corpus_sha256': sha,
            'doc_count': n,
        }
        date_tag = datetime.now(timezone.utc).strftime('%Y%m%d')
        index_name = f'bm25_{date_tag}.pkl'
        tmp = out_dir / (index_name + '.tmp')
        target = out_dir / index_name
        with open(tmp, 'wb') as f:
            pickle.dump(payload, f, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(tmp, target)
        meta_obj = {
            'index_file': index_name,
            'doc_count': n,
            'corpus_file': corpus.name,
            'corpus_sha256': sha,
            'tokenizer': cfg['TOKENIZER'],
            'k1': cfg['K1'],
            'b': cfg['B'],
            'created_at': datetime.now(timezone.utc).isoformat(),
        }
        (out_dir / 'bm25_meta.json').write_text(
            json.dumps(meta_obj, ensure_ascii=False, indent=2), encoding='utf-8')

        # 加载侧计数一致性断言（依赖 rank_bm25；未装则给出明确指引）
        try:
            from rag.retrieval.bm25_client import BM25Retriever
            r = BM25Retriever()
            c = r.count()
            r.close()
            assert c == n, f'count 不符：{c} != {n}'
        except ImportError:
            self.stdout.write('（rank_bm25 未安装，跳过加载断言；安装后请复跑）')

        dur = time.time() - t0
        tok_total = sum(len(t) for t in tokens)
        self.stdout.write(f'完成：doc_count={n} 唯一id={len(set(doc_ids))} token总数={tok_total} '
                          f'用时 {dur:.1f}s')
        self.stdout.write(f'产物：{target} ({target.stat().st_size:,} B) + bm25_meta.json')
        self.stdout.write(f'corpus_sha256={sha[:16]}…')
