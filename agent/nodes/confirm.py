# -*- coding: utf-8 -*-
"""hitl_gate 节点（M3-1 占位）：置 require_confirm=True / status=待确认。

🔴 骨架**不阻塞、不写库**（真实 HITL 中断与落库属 M3-6/M3-9）。
"""
from ..state import AgentState, NODE_HITL, STATUS_PENDING_CONFIRM, append_trace


def hitl_gate_node(state: AgentState) -> dict:
    summary = "HITL 门占位：require_confirm=True（骨架不阻塞不写库）"
    return {
        "require_confirm": True,
        "status": STATUS_PENDING_CONFIRM,
        "trace": append_trace(state, NODE_HITL, summary),
    }
