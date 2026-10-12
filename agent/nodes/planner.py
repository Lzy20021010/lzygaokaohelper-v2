# -*- coding: utf-8 -*-
"""planner 节点（M3-1 占位）：生成单步 plan_steps。

重规划语义（M3-4 前为占位）：若 trace 中已进过 planner（即重规划再入），
则**不再变化步骤**；重规划次数判定由 graph.route_after_tool 基于 trace 完成。
"""
from ..state import AgentState, NODE_PLANNER, append_trace

# intent → 占位工具名（M3-2 落地 TOOL_REGISTRY 后由注册表解析）
_INTENT_TO_TOOL = {
    "search": "rag_search",
    "batch_fill": "batch_fill",
    "gradient": "calc_gradient",
    "qa": "wps_kb_query",
    "export": "export_report",
    "unknown": "noop",
}


def planner_node(state: AgentState) -> dict:
    """生成单步步骤；重规划再入时保持步骤不变。"""
    trace = state.get("trace") or []
    replan_reentry = sum(1 for e in trace if e.get("node") == NODE_PLANNER) > 0
    if replan_reentry:
        steps = list(state.get("plan_steps") or [])
        summary = "重规划再入（占位：步骤不变，共 %d 步）" % len(steps)
    else:
        tool = _INTENT_TO_TOOL.get(state.get("intent") or "unknown", "noop")
        steps = [{"tool": tool, "args": {}}]
        summary = "单步计划：tool=%s" % tool
    return {
        "plan_steps": steps,
        "trace": append_trace(state, NODE_PLANNER, summary),
    }
