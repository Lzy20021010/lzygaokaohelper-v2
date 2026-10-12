# -*- coding: utf-8 -*-
"""M3-1 · LangGraph 状态图组装（图结构：M3 实施方案 §3.3）。

    START → intent → planner → tool_exec ─(sufficient?)─► assemble → hitl_gate → END
                          ▲                 │否
                          └─────────────────┘（重规划，受 MAX_REPLANS 上限保护）

使用 langgraph 1.2.x 官方 API：StateGraph / START / END / add_node /
add_edge / add_conditional_edges / compile / invoke。
"""
from langgraph.graph import END, START, StateGraph

from .nodes import (
    assemble_node,
    hitl_gate_node,
    intent_node,
    planner_node,
    tool_exec_node,
)
from .state import (
    NODE_ASSEMBLE,
    NODE_HITL,
    NODE_INTENT,
    NODE_PLANNER,
    NODE_TOOL,
    AgentState,
)


def route_after_tool(state: AgentState) -> str:
    """条件边：结果充足 → assemble；不足 → planner 重规划（受 MAX_REPLANS 上限保护，
    上限从 settings.AGENT_CONFIG 读取，防死循环）。"""
    result = state.get("tool_result") or {}
    if result.get("sufficient"):
        return NODE_ASSEMBLE
    replans = sum(1 for e in (state.get("trace") or []) if e.get("node") == NODE_PLANNER) - 1
    from django.conf import settings  # 延迟导入：保持节点纯函数域（仅图路由需要）

    max_replans = int(settings.AGENT_CONFIG.get("MAX_REPLANS", 2))
    return NODE_PLANNER if replans < max_replans else NODE_ASSEMBLE


def build_graph():
    """构建 StateGraph(AgentState) → 编译返回可执行图。"""
    g = StateGraph(AgentState)
    g.add_node(NODE_INTENT, intent_node)
    g.add_node(NODE_PLANNER, planner_node)
    g.add_node(NODE_TOOL, tool_exec_node)
    g.add_node(NODE_ASSEMBLE, assemble_node)
    g.add_node(NODE_HITL, hitl_gate_node)

    g.add_edge(START, NODE_INTENT)
    g.add_edge(NODE_INTENT, NODE_PLANNER)
    g.add_edge(NODE_PLANNER, NODE_TOOL)
    g.add_conditional_edges(NODE_TOOL, route_after_tool, [NODE_ASSEMBLE, NODE_PLANNER])
    g.add_edge(NODE_ASSEMBLE, NODE_HITL)
    g.add_edge(NODE_HITL, END)
    return g.compile()


_graph = None


def get_graph():
    """模块级单例（避免重复编译）。"""
    global _graph
    if _graph is None:
        _graph = build_graph()
    return _graph
