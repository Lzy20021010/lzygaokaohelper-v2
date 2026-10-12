# -*- coding: utf-8 -*-
"""tool_exec 节点（M3-1 占位）：**不调用任何真实工具**（M3-2/M3-3 落地）。

sufficient 由 simulate_insufficient 冒烟通道决定，用于验证条件边可分支。
"""
from ..state import AgentState, NODE_TOOL, append_trace


def tool_exec_node(state: AgentState) -> dict:
    steps = state.get("plan_steps") or []
    tool_name = steps[0].get("tool") if steps else ""
    insufficient = bool(state.get("simulate_insufficient", False))
    result = {"sufficient": not insufficient, "items": []}
    summary = "占位执行 tool=%s → sufficient=%s" % (tool_name or "n/a", result["sufficient"])
    return {
        "tool_name": tool_name,
        "tool_args": steps[0].get("args", {}) if steps else {},
        "tool_result": result,
        "trace": append_trace(state, NODE_TOOL, summary),
    }
