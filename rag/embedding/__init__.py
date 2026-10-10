# rag.embedding —— 向量化 Provider 抽象层（M2-4）
from .base import EmbeddingProvider
from .qwen_provider import QwenDashscopeEmbedding

__all__ = ['EmbeddingProvider', 'QwenDashscopeEmbedding']
