import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from rag.embedding.qwen_provider import QwenDashscopeEmbedding, EmbeddingError


class Command(BaseCommand):
    help = '语料全量向量化（M2-4）：JSONL → [N,1024] float32 .npy + id_map.json + embedding_meta.json'

    def add_arguments(self, parser):
        parser.add_argument('--file', type=str, default=None, help='语料 JSONL（默认取纯日期最新全量文件）')
        parser.add_argument('--out', type=str, default=None, help='输出目录（默认 BASE_DIR/rag_index）')
        parser.add_argument('--limit', type=int, default=None, help='仅前 N 条（子集验证用）')
        parser.add_argument('--batch', type=int, default=20)
        parser.add_argument('--progress-every', type=int, default=100)

    def _default_file(self):
        import re
        base = settings.BASE_DIR / 'rag_corpus'
        cands = sorted(base.glob('admission_corpus_*.jsonl'))
        full = [f for f in cands if re.fullmatch(r'admission_corpus_\d{8}\.jsonl', f.name)]
        pool = full or cands
        if not pool:
            raise CommandError('未找到语料文件')
        return pool[-1]

    def handle(self, *args, **opts):
        import dashscope
        host = dashscope.base_http_api_url.split('//')[-1].split('/')[0]
        src = Path(opts['file']) if opts['file'] else self._default_file()
        out = Path(opts['out']) if opts['out'] else Path(settings.BASE_DIR) / 'rag_index'
        out.mkdir(parents=True, exist_ok=True)
        limit = opts['limit']
        prov = QwenDashscopeEmbedding()
        batch = min(opts['batch'], prov.MAX_BATCH)

        t0 = time.time()
        sha = hashlib.sha256(src.read_bytes()).hexdigest()
        ids, texts = [], []
        with open(src, encoding='utf-8') as f:
            for line in f:
                if limit and len(texts) >= limit:
                    break
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                ids.append(rec['admission_data_id'])
                texts.append(rec['text'])
        N = len(texts)
        self.stdout.write(f'语料={src.name} N={N} dim={prov.dim} model={prov.model} batch={batch} host={host}')

        matrix = np.zeros((N, prov.dim), dtype=np.float32)
        try:
            for i in range(0, N, batch):
                chunk = texts[i:i + batch]
                vecs = prov.embed_texts(chunk)  # 任一批失败直接抛错中止——不落盘半截
                matrix[i:i + len(chunk)] = np.asarray(vecs, dtype=np.float32)
                done = i + len(chunk)
                if done % (batch * opts['progress_every']) < batch and done < N:
                    self.stdout.write(f'  进度 {done}/{N} 用时 {time.time()-t0:.0f}s')
        except EmbeddingError as e:
            raise CommandError(f'向量化失败，未落盘（不写半截）：{e}')

        # 结构自检
        if not np.isfinite(matrix).all():
            raise CommandError('存在 NaN/Inf，拒绝落盘')
        assert matrix.shape == (N, prov.dim) and matrix.dtype == np.float32

        npy = out / 'embeddings_qwen37_1024.npy'
        idm = out / 'id_map.json'
        met = out / 'embedding_meta.json'
        import os as _os
        # 注意：np.save 会给无 .npy 后缀的路径自动补 .npy —— tmp 必须显式以 .npy 结尾
        tmp = Path(str(npy)[:-4] + '.tmp.npy')
        np.save(tmp, matrix)
        _os.replace(tmp, npy)  # Windows 原子覆盖，保证幂等复跑
        id_map = {str(i): aid for i, aid in enumerate(ids)}
        idm.write_text(json.dumps(id_map, ensure_ascii=False), encoding='utf-8')
        meta = {
            'provider': prov.name, 'model': prov.model, 'dim': prov.dim, 'count': N,
            'contract_version': 'RAG-META-CONTRACT-20261009-v1',
            'corpus_sha256': sha, 'base_url_host': host,
            'created_at': datetime.now(timezone.utc).isoformat(), 'batch_size': batch,
        }
        met.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding='utf-8')
        self.stdout.write(f'完成 {N} 条 用时 {time.time()-t0:.1f}s')
        for p in (npy, idm, met):
            self.stdout.write(f'  {p} {p.stat().st_size:,} B')
