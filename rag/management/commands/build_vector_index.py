"""build_vector_index —— 语料向量导入 Milvus（M2-5）。只读输入产物，不修改任何文件。"""
import json
import re
import time
from pathlib import Path

import numpy as np
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from rag.vectorstore.milvus_client import MilvusVectorStore, SCALAR_FIELDS


class Command(BaseCommand):
    help = '将 rag_index 向量产物导入 Milvus 集合 admission_corpus（主键幂等 upsert）'

    def add_arguments(self, parser):
        parser.add_argument('--file', type=str, default=None, help='语料 JSONL（默认最新纯日期全量文件）')
        parser.add_argument('--npy', type=str, default=None)
        parser.add_argument('--idmap', type=str, default=None)
        parser.add_argument('--drop', action='store_true', help='导入前删除集合（强制重建）')
        parser.add_argument('--limit', type=int, default=None)
        parser.add_argument('--batch', type=int, default=500)

    def _default_corpus(self):
        base = Path(settings.BASE_DIR) / 'rag_corpus'
        cands = sorted(base.glob('admission_corpus_*.jsonl'))
        full = [f for f in cands if re.fullmatch(r'admission_corpus_\d{8}\.jsonl', f.name)]
        if not full:
            raise CommandError('未找到全量语料（admission_corpus_YYYYMMDD.jsonl）')
        return full[-1]

    def handle(self, *args, **opts):
        t0 = time.time()
        corpus = Path(opts['file']) if opts['file'] else self._default_corpus()
        npy = Path(opts['npy']) if opts['npy'] else Path(settings.BASE_DIR) / 'rag_index' / 'embeddings_qwen37_1024.npy'
        idm = Path(opts['idmap']) if opts['idmap'] else Path(settings.BASE_DIR) / 'rag_index' / 'id_map.json'
        for label, p in (('语料', corpus), ('向量', npy), ('id_map', idm)):
            if not p.exists():
                raise CommandError(f'{label}文件缺失：{p}')

        rows_meta = []
        with open(corpus, encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line:
                    rows_meta.append(json.loads(line))
        M = np.load(npy)
        id_map = json.loads(idm.read_text(encoding='utf-8'))

        n_all = len(rows_meta)
        if M.shape[0] != n_all or len(id_map) != n_all:
            raise CommandError(f'三者行数不一致：语料 {n_all} / npy {M.shape[0]} / id_map {len(id_map)}')
        for i in range(0, n_all, 997):   # 抽样对齐校验（含首尾全检由 id 断言兜底）
            assert int(id_map[str(i)]) == int(rows_meta[i]['admission_data_id']), f'id_map 与语料行序不一致 @ {i}'
        assert int(id_map[str(n_all - 1)]) == int(rows_meta[-1]['admission_data_id'])

        limit = opts['limit'] or n_all
        limit = min(limit, n_all)

        store = MilvusVectorStore()
        if opts['drop']:
            dropped = store.drop_collection()
            self.stdout.write(f'drop 旧集合: {dropped}')
        created = store.ensure_collection()
        self.stdout.write(f'集合 {store.collection}（{"新建" if created else "已存在"}）'
                          f' index={store.index_used} metric={store.metric} dim={store.dim} uri={store.uri}')

        batch = max(1, opts['batch'])
        upserted = 0
        pk_first = None
        pk_mid = None
        pk_last = None
        for i in range(0, limit, batch):
            chunk_rows = []
            for j in range(i, min(i + batch, limit)):
                meta = rows_meta[j]['metadata']
                row = {store.pk_field: int(rows_meta[j]['admission_data_id']),
                       'vector': [float(x) for x in M[j]]}
                row.update(store._norm_scalar(meta))
                chunk_rows.append(row)
            if pk_first is None:
                pk_first = chunk_rows[0]
            mid_i = limit // 2
            if pk_mid is None and i <= mid_i < i + batch:
                pk_mid = chunk_rows[mid_i - i]
            pk_last = chunk_rows[-1]  # 记录首/中/尾样本主键用于回查
            upserted += store.upsert(chunk_rows)
            if (i // batch) % 10 == 0:
                self.stdout.write(f'  进度 {min(i + batch, limit)}/{limit}')

        final = store.count()
        dur = time.time() - t0
        # 断言策略：全量（无 --limit）必须严格相等；子集模式为"向既有库幂等 upsert"，
        # 只断言 总数>=本批 且 本次首/中/尾主键均可查回（子集重跑不得误报实体数不符）
        probe_ids = [int(x[store.pk_field]) for x in (pk_first, pk_mid, pk_last)]
        missing = [i for i in probe_ids if store.query_by_id(i) is None]
        self.stdout.write(f'完成：upsert={upserted} count()={final} 本次导入={limit} '
                          f'回查缺失={missing} 用时 {dur:.1f}s')
        if missing:
            raise CommandError(f'本批主键回查缺失：{missing}')
        if opts['limit'] is None and final != limit:
            raise CommandError(f'全量实体数不符：count={final} != {limit}')
        if final < limit:
            raise CommandError(f'实体数异常偏低：count={final} < {limit}')
        self.stdout.write(f'schema 标量字段: {list(SCALAR_FIELDS)}')
        store.close()
