# -*- coding: utf-8 -*-
"""intent 节点（M3-1 占位）：规则式意图识别。

仅依赖标准库 + agent.state（硬约束 #4）；不接 LLM、不检索、不写库。
"""
from ..state import AgentState, NODE_INTENT, STATUS_PENDING_GENERATION, append_trace

# 规则式关键词 → 意图标签（M3-3 起由 LLM Function Calling 取代）
_RULES = [
    ("search", ("搜索", "查", "找")),
    ("batch_fill", ("生成", "填报", "志愿")),
    ("qa", ("经验", "政策", "怎么")),
]


def intent_node(state: AgentState) -> dict:
    """NL → intent（+ criteria 占位）。"""
    text = state.get("user_input") or ""
    intent = "unknown"
    for label, kws in _RULES:
        if any(k in text for k in kws):
            intent = label
            break
    summary = "intent=%s（规则占位，criteria 空）" % intent
    return {
        "intent": intent,
        "criteria": {},
        "status": STATUS_PENDING_GENERATION,
        "trace": append_trace(state, NODE_INTENT, summary),
    }
