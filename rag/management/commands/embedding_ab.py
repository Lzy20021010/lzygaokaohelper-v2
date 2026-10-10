import json
import random
import time

from django.conf import settings
from django.core.management.base import BaseCommand

from rag.embedding.qwen_provider import QwenDashscopeEmbedding


class Command(BaseCommand):
    help = 'Embedding 抽样实测（M2-4 验证5）：随机 100 条 → 耗时/维度/示例相似度'

    def add_arguments(self, parser):
        parser.add_argument('--file', type=str, default=None)
        parser.add_argument('--n', type=int, default=100)

    def _corpus(self, opt):
        import glob, os, re
        if opt:
            return opt
        cands = sorted(glob.glob(str(settings.BASE_DIR / 'rag_corpus' / 'admission_corpus_*.jsonl')))
        # 默认仅认"纯日期全量文件"，防误选 *_since<N> 增量文件（同 validate_rag_corpus 教训）
        full = [c for c in cands if re.fullmatch(r'admission_corpus_\d{8}\.jsonl', os.path.basename(c))]
        if not full:
            raise CommandError('未找到全量语料文件（admission_corpus_YYYYMMDD.jsonl）')
        return full[-1]

    def handle(self, *args, **opts):
        import dashscope
        host = dashscope.base_http_api_url.split('//')[-1].split('/')[0]
        self.stdout.write(f'base host（自证）: {host}')
        path = self._corpus(opts['file'])
        rows = [json.loads(l) for l in open(path, encoding='utf-8')]
        random.seed(42)
        sample = random.sample(rows, min(opts['n'], len(rows)))
        prov = QwenDashscopeEmbedding()
        self.stdout.write(f'model={prov.model} dim={prov.dim}')

        t0 = time.time()
        vecs, done = [], 0
        for i in range(0, len(sample), prov.MAX_BATCH):
            vecs.extend(prov.embed_texts([r['text'] for r in sample[i:i + prov.MAX_BATCH]]))
            done += len(sample[i:i + prov.MAX_BATCH])
        dur = time.time() - t0
        import numpy as np
        M = np.asarray(vecs, dtype=np.float32)
        self.stdout.write(f'条数={done} 耗时={dur:.2f}s ({dur/done*1000:.0f}ms/条) shape={M.shape}')
        def cos(a, b):
            return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))
        self.stdout.write(f'示例 文本0 vs 文本1（不同专业）cos={cos(M[0], M[1]):.4f}')
        v_again = prov.embed_texts([sample[0]['text']])[0]
        self.stdout.write(f'同文本重编码 cos={cos(M[0], np.asarray(v_again, dtype=np.float32)):.6f}')
