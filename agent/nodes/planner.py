# -*- coding: utf-8 -*-

"""planner 节点（M3-4）：首次 build_plan；再入 replan（放宽，受 MAX_REPLANS 保护）。

重规划次数判定与 graph.route_after_tool 同口径（trace 中 planner 出现次数）；
M3-1 的 _INTENT_TO_TOOL 占位映射已删除——工具名由 intent 节点经 M3-3 映射给出。
"""

from ..state import AgentState, NODE_PLANNER, append_trace


def _describe_diff(old_steps, new_steps):
    if old_steps == new_steps:
        return "无可放宽项（步骤保持）"
    old_args = (old_steps[0].get("args") or {}) if old_steps else {}
    new_args = (new_steps[0].get("args") or {}) if new_steps else {}
    removed = sorted(set(old_args) - set(new_args))
    if "top_k" in new_args and old_args.get("top_k") != new_args.get("top_k"):
        return "放宽项=top_k %s→%s" % (old_args.get("top_k"), new_args.get("top_k"))
    if {"year", "admission_year"} & set(removed):
        return "放宽项=移除年份约束"
    if "major_category" in removed and "major_name" in new_args:
        return "放宽项=大类→专业名 CONTAINS"
    if removed:
        return "放宽项=移除约束 %s" % removed
    return "放宽项=步骤调整"


def planner_node(state: AgentState) -> dict:
    from ..planning import build_plan, replan

    trace = state.get("trace") or []
    reentry = any(e.get("node") == NODE_PLANNER for e in trace)
    old = list(state.get("plan_steps") or [])
    if reentry:
        steps = replan(state)
        summary = "重规划：%s（步骤 %d→%d）" % (
            _describe_diff(old, steps), len(old), len(steps))
    else:
        steps = build_plan(state)
        first = steps[0]["tool"] if steps else "无"
        summary = "规划：步骤数=%d｜首步=%s" % (len(steps), first)
    return {"plan_steps": steps, "trace": append_trace(state, NODE_PLANNER, summary)}