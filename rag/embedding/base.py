class EmbeddingProvider:
    """Embedding Provider 抽象（M2-4）：子类实现 embed_texts。"""

    name = ''
    dim = 0

    def embed_texts(self, texts):
        """输入文本列表（batch 上限由子类定义），返回等长二维向量列表。失败抛异常，不得半截返回。"""
        raise NotImplementedError
