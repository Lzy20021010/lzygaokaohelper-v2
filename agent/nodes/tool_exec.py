# -*- coding: utf-8 -*-

"""tool_exec 节点（M3-4）：dry_run 保持 M3-1 占位口径；真机执行**首步**（只读）。

- dry_run=True：不执行任何工具（零 LLM/零检索），sufficient 由 simulate_insufficient
  决定——**M3-1 冒烟语义不变**（多步推进的 step 游标归 M3-5，本步只执行首步）。
- 真机：validate_and_call(step.tool, step.args)——非法参数不执行（validate 内置）；
  占位工具（ready=False）直接 ToolNotReadyError（M3-7/M4-6 显式文案优先于必填校验，
  对齐 M3-3 §八-11 口径）；结果统一包 sufficient=is_sufficient(r)。
- 🔴 异常不崩图：ToolError/未预期异常 → tool_result={"error", "sufficient": False}，
  交条件边重规划（§七 硬约束 7）；零写库（全部注册工具只读，batch_fill 不落库）。
"""

from ..state import AgentState, NODE_TOOL, append_trace


def tool_exec_node(state: AgentState) -> dict:
    steps = state.get("plan_steps") or []
    step = steps[0] if steps else None
    tool_name = (step or {}).get("tool") or state.get("tool_name") or ""
    tool_args = dict((step or {}).get("args") or state.get("tool_args") or {})

    if bool(state.get("dry_run")):
        insufficient = bool(state.get("simulate_insufficient"))
        result = {"sufficient": not insufficient, "items": []}
        summary = "dry_run 占位执行 tool=%s → sufficient=%s" % (tool_name or "n/a",
                                                             result["sufficient"])
        return {"tool_name": tool_name, "tool_args": tool_args,
                "tool_result": result, "trace": append_trace(state, NODE_TOOL, summary)}

    from ..planning import is_sufficient
    from ..tools import TOOL_REGISTRY, ToolError, validate_and_call

    if step is None:
        result = {"sufficient": False, "error": "无计划步骤"}
    else:
        entry = TOOL_REGISTRY.get(tool_name)
        try:
            if entry is None:
                raise ToolError("未知工具 %s" % tool_name)
            if not entry["ready"]:
                entry["callable"](**tool_args)   # 占位桩必抛 ToolNotReadyError（M3-7/M4-6）
            r = validate_and_call(tool_name, tool_args)
            wrapped = {"tool": tool_name}
            if isinstance(r, dict):
                wrapped.update(r)
            else:
                wrapped["data"] = r
            wrapped["sufficient"] = is_sufficient(r)
            result = wrapped
        except ToolError as e:
            result = {"tool": tool_name,
                      "error": "%s: %s" % (type(e).__name__, e), "sufficient": False}
        except Exception as e:
            result = {"tool": tool_name,
                      "error": "未预期 %s: %s" % (type(e).__name__, e), "sufficient": False}
    summary = "执行 tool=%s → sufficient=%s%s" % (
        tool_name or "n/a", result.get("sufficient"),
        ("｜error=" + str(result.get("error"))[:80]) if result.get("error") else "")
    return {"tool_name": tool_name, "tool_args": tool_args,
            "tool_result": result, "trace": append_trace(state, NODE_TOOL, summary)}