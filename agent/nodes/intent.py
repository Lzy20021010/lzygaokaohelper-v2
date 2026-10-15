# -*- coding: utf-8 -*-

"""intent 节点（M3-4）：NL → intent + criteria（经 M3-3 map_tool_call）。

- dry_run=True（agent_smoke / agent_run --dry-run）：use_llm=False，仅确定性规则映射；
  真机路径缺省走 LLM 主路径（LLM 不可用由 M3-3 内部**显式**降级 fallback）。
- 意图即所选工具名（intent = tool_name）；criteria 仅留白名单 16 键子集（留痕通道）。
- 映射失败**不崩图**：写 error + intent=unknown + criteria/tool_* 置空（M3-1-OC-1 口径：
  error 由错误处理路径显式落状态），下游按 unknown 走最泛兜底或终止。
"""

from ..state import AgentState, NODE_INTENT, STATUS_PENDING_GENERATION, append_trace


def intent_node(state: AgentState) -> dict:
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
            "status": STATUS_PENDING_GENERATION,
        }
    except (ToolError, FunctionCallError) as e:
        summary = "intent=unknown｜映射失败：%s" % e
        delta = {
            "intent": "unknown",
            "criteria": {},
            "tool_name": "",
            "tool_args": {},
            "raw": {},
            "status": STATUS_PENDING_GENERATION,
            "error": str(e),
        }
    delta["trace"] = append_trace(state, NODE_INTENT, summary)
    return delta