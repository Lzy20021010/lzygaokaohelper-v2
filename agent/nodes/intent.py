# -*- coding: utf-8 -*-

"""intent 节点（M3-4 真实化；M3-5 起 status 置位一律经状态机）。

- NL → intent + criteria：经 M3-3 map_tool_call；dry_run=True 仅确定性规则映射（零 LLM）。
- status 初始化经 statemachine.transition（未设置→待生成 唯一入口；不可跳变）。
- 映射失败不崩图：error/intent=unknown 照常写，状态初始化仍执行。
"""

from ..state import (AgentState, NODE_INTENT, STATUS_CONFIRMED,
                   STATUS_PENDING_CONFIRM, append_trace)


def intent_node(state: AgentState) -> dict:
    from .. import statemachine as sm
    from ..function_calling import FunctionCallError, map_tool_call
    from ..planning import extract_criteria
    from ..tools import ToolError

    text = state.get("user_input") or ""
    use_llm = not bool(state.get("dry_run"))
    try:
        mapped = map_tool_call(text, student_id=state.get("student_id"), use_llm=use_llm)
        tool_name = mapped["tool_name"]
        tool_args = mapped["tool_args"]
        criteria = extract_criteria(tool_args)
        summary = "intent=%s（source=%s）｜criteria 键：%s" % (
            tool_name, mapped["source"], sorted(criteria.keys()) or "无")
        delta = {
            "intent": tool_name,
            "criteria": criteria,
            "tool_name": tool_name,
            "tool_args": tool_args,
            "raw": mapped.get("raw") or {},
        }
    except (ToolError, FunctionCallError) as e:
        summary = "intent=unknown｜映射失败：%s" % e
        delta = {
            "intent": "unknown",
            "criteria": {},
            "tool_name": "",
            "tool_args": {},
            "raw": {},
            "error": str(e),
        }
    # M3-5：状态初始化经状态机（未设置→待生成），迁移留痕合并为本节点唯一 trace 条目
    # M4-6（§3.8 推论·偏差 D-1）：CLI 探针种子 待确认/已确认 为"会话态初值"，不经状态机
    #（已确认→待生成 属非法迁移，直传必抛 StateTransitionError）；待生成/未设置 路径与
    #  HEAD 逐字一致（幂等/初始化仍走状态机，trace 条数与文案不受影响）。
    seed = state.get("status") or None
    if seed in (STATUS_PENDING_CONFIRM, STATUS_CONFIRMED):
        delta["trace"] = append_trace(state, NODE_INTENT, summary)
        return delta
    delta.update(sm.transition(state, sm.initial_status(), reason=summary, node=NODE_INTENT))
    return delta