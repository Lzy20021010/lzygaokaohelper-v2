import time

from django.conf import settings

from ai_analysis.services.dashscope_setup import setup_dashscope
from .base import EmbeddingProvider

setup_dashscope()  # 统一专属域名（M2-4）


class EmbeddingError(RuntimeError):
    pass


class QwenDashscopeEmbedding(EmbeddingProvider):
    """
    原生 dashscope SDK 的 qwen3.7-text-embedding 实现（Lzy 定稿 2026-10-10）。
    - batch <= 20（该模型上限）；dimension=1024（契约固定）
    - 失败重试 3 次指数退避；仍失败抛 EmbeddingError（调用方不得半截落盘）
    - 按 text_index 还原顺序，保证与输入一一对应
    """

    MAX_BATCH = 20
    name = 'dashscope-native'

    def __init__(self, model=None, dimension=1024):
        from dashscope import TextEmbedding
        self._call = TextEmbedding.call
        cfg = settings.ALIYUN_BAILIAN_CONFIG
        self.model = model or cfg.get('EMBEDDING_MODEL', 'qwen3.7-text-embedding')
        self.api_key = cfg.get('API_KEY')
        self.dim = dimension
        if not self.api_key:
            raise EmbeddingError('未配置 ALIYUN_API_KEY')

    def embed_texts(self, texts):
        if len(texts) > self.MAX_BATCH:
            raise EmbeddingError(f'单批超过上限 {self.MAX_BATCH}')
        last_err = None
        for attempt in range(1 + 3):  # 首次 + 重试3次（提示词口径）
            try:
                resp = self._call(model=self.model, input=list(texts),
                                  api_key=self.api_key, dimension=self.dim)
                if getattr(resp, 'status_code', None) == 200 and getattr(resp, 'code', '') in ('', None, '200'):
                    data = resp.output['embeddings']
                    vecs = [None] * len(texts)
                    for item in data:
                        idx = int(item.get('text_index', -1))
                        if 0 <= idx < len(texts):
                            vecs[idx] = item['embedding']
                    if any(v is None or len(v) != self.dim for v in vecs):
                        raise EmbeddingError('返回向量数量/维度不完整')
                    return vecs
                last_err = f'code={getattr(resp, "code", "?")} msg={str(getattr(resp, "message", ""))[:120]}'
            except EmbeddingError:
                raise
            except Exception as e:  # 网络等瞬态错误
                last_err = f'{type(e).__name__}: {str(e)[:120]}'
            if attempt < 3:
                time.sleep(2 ** attempt)  # 指数退避 1s/2s/4s
        raise EmbeddingError(f'批调用重试耗尽: {last_err}')
