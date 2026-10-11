import re

import jieba

# 仅含标点/空白（无任何 字母数字/下划线/中文）的 token 丢弃；CJK 基本区+扩展A 视为有效
_NON_PUNCT = re.compile(r'[0-9A-Za-z_\u4e00-\u9fff\u3400-\u4dbf]')


def tokenize(text):
    """
    BM25 统一分词（M2-6 契约）：jieba 搜索模式 -> 小写（对中文无影响）-> 去纯空白/纯标点。
    建索引与查询【必须共用本函数】——保证确定性；纯函数、无副作用、同输入必同输出。
    刻意【不】引入停用词表与词干化（会伤召回，见提示词 §6.2）。
    """
    if text is None or str(text).strip() == '':
        return []
    out = []
    for tok in jieba.lcut_for_search(str(text)):
        t = tok.strip().lower()
        if t and _NON_PUNCT.search(t):
            out.append(t)
    return out
