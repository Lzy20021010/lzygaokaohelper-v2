# -*- coding: utf-8 -*-
"""档位判定唯一实现（候选池 API-R1 与 RAG 检索共用）。

🔴 禁在别处另写一份区间判定：两套口径必然漂移（红线 15 不加转换层）。
🔴 区间为半开 [lo, hi)，hi 为 None 表示不封顶；落不进任何窗口返回 None。
"""

DEFAULT_RANK_WINDOW = (
    ('rush', 0.60, 0.90),
    ('stable', 0.90, 1.10),
    ('safe', 1.10, 1.40),
    ('pillow', 1.40, None),
)
DEFAULT_SCORE_WINDOW = (
    ('rush', -20.0, -5.0),
    ('stable', -5.0, 5.0),
    ('safe', 5.0, 20.0),
    ('pillow', 20.0, None),
)


def band_of(value, window):
    """半开区间 [lo, hi)；hi is None 表示不封顶。落不进任何窗口返回 None。"""
    for name, lo, hi in window:
        if value >= lo and (hi is None or value < hi):
            return name
    return None
