# -*- coding: utf-8 -*-
"""assemble 节点（M3-1 占位）：组装候选行（空）、answer 占位文案。

真实组装（梯度 + 排序 + 溯源）属 M3-5。
"""
from ..state import AgentState, NODE_ASSEMBLE, STATUS_PENDING_GENERATION, append_trace


def assemble_node(state: AgentState) -> dict:
    summary = "占位组装：candidates=0/sources=0"
    return {
        "candidates": [],
        "sources": [],
        "status": STATUS_PENDING_GENERATION,
        "answer": "（M3-1 骨架占位回答：图可运行、节点可观测、条件边可分支）",
        "trace": append_trace(state, NODE_ASSEMBLE, summary),
    }
