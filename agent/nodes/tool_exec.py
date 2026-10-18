# -*- coding: utf-8 -*-

"""tool_exec 节点（M3-4 真机首步 → M3-9 多步游标）。

- dry_run=True：语义与 M3-4 完全一致（不执行任何工具、零 LLM/零检索）；按步各写 1 条
  "dry_run 占位执行 tool=X → sufficient=Y" trace（单步时与 M3-4 逐字一致），新增 step_index。
- 真机：自游标起**逐步执行** plan_steps 至完成（节点内部推进，graph.py 零改动）：
  1. 步骤间数据传递：该工具 schema.properties 含 `rows` 且 args 未带 → 注入前序累计行
     的最小形状 [{"admission_data_id": …}]（≤ TOOL_DEFAULT_TOP_K，不臆造其它字段）；
  2. 占位工具（ready=False）先触发占位桩（M4-6 显式文案优先于必填校验）；
  3. 其余经 validate_and_call（非法参数不执行）；
  4. 每步 1 条 trace："执行 step i/n tool=X → rows=k"；
  5. 异常不崩图：ToolError/未预期异常 → error 并 break（游标停在失败步）。
- **单步不变式**（len(steps)==1）：tool_result 与 M3-4 同形（{"tool", **r, "sufficient":
  is_sufficient(r)}）；多步：聚合返回（results=末个产行步的行，无则累计行；count/degraded/
  sufficient/steps_executed；error 附带且 sufficient=False）。
- 游标起点＝state.step_index；**若已耗尽（≥步数）则视为新一轮完整执行（复位 0）**——
  保证重规划再入仍会真实重跑放宽后的计划（M3-4 不回归），中断后重入则从失败步续跑。
🔴 零写库：全部注册工具只读（batch_fill 候选不落库；落库唯一入口 scenario.commit_plan）。
"""

from ..state import AgentState, NODE_TOOL, append_trace


def _chain_trace(state, summaries):
    """在同一节点访问内按序追加多条 trace（不原地修改 state）。"""
    cur = dict(state)
    cur["trace"] = list(state.get("trace") or [])
    for s in summaries:
        cur["trace"] = append_trace(cur, NODE_TOOL, s)
    return cur["trace"]


def tool_exec_node(state: AgentState) -> dict:
    from django.conf import settings

    from .. import exports
    from ..planning import is_sufficient
    from ..statemachine import StateTransitionError
    from ..tools import TOOL_REGISTRY, ToolError, validate_and_call

    steps = list(state.get("plan_steps") or [])
    n_total = len(steps)

    # ---- dry_run：不执行任何工具（M3-4 语义保持）----
    if bool(state.get("dry_run")):
        insufficient = bool(state.get("simulate_insufficient"))
        result = {"sufficient": not insufficient, "items": []}
        names = [s.get("tool") for s in steps] if steps else [state.get("tool_name") or "n/a"]
        summaries = ["dry_run 占位执行 tool=%s → sufficient=%s"
                     % (n or "n/a", not insufficient) for n in names]
        first = steps[0] if steps else {}
        return {"tool_name": first.get("tool") or state.get("tool_name") or "",
                "tool_args": dict(first.get("args") or state.get("tool_args") or {}),
                "tool_result": result,
                "step_index": n_total,
                "trace": _chain_trace(state, summaries)}

    # ---- 真机：多步游标 ----
    if n_total == 0:
        return {"tool_name": state.get("tool_name") or "",
                "tool_args": dict(state.get("tool_args") or {}),
                "tool_result": {"sufficient": False, "error": "无计划步骤"},
                "step_index": 0,
                "trace": _chain_trace(state, ["执行 tool=n/a → sufficient=False｜无计划步骤"])}

    start = int(state.get("step_index") or 0)
    if start >= n_total:      # 耗尽→新一轮完整执行（重规划再入必须重跑放宽后的计划）
        start = 0

    top_cap = int(settings.AGENT_CONFIG.get("TOOL_DEFAULT_TOP_K", 20))
    accumulated, last_rows, summaries = [], [], []
    error = None
    export_status = None
    export_trace = None
    executed = 0
    single_r = None
    single_name = ""
    last_args = {}

    for idx in range(start, n_total):
        step = steps[idx] or {}
        name = step.get("tool") or ""
        args = dict(step.get("args") or {})
        entry = TOOL_REGISTRY.get(name)
        executed += 1
        # ① M4-6：仅 export_report——前置校验（非法即 ToolError，不执行、不落盘、不迁移）
        if name == "export_report":
            try:
                exports.assert_can_export(state)
                exports.assert_plan_scope(state, args.get("plan_id"))
            except exports.ExportPreconditionError as e:
                error = "ToolError: %s" % e
                summaries.append("执行 step %d/%d tool=%s → rows=0｜error=%s" % (idx + 1, n_total, name, error[:80]))
                break
        if entry is None:
            error = "ToolError: 未知工具 %s" % name
            summaries.append("执行 step %d/%d tool=%s → rows=0｜error=%s" % (idx + 1, n_total, name or "n/a", error))
            break
        props = entry["json_schema"].get("properties") or {}
        if "rows" in props and not args.get("rows") and accumulated:
            args["rows"] = [{"admission_data_id": r["admission_data_id"]}
                             for r in accumulated
                             if isinstance(r, dict) and r.get("admission_data_id") is not None][:top_cap]
        try:
            if not entry["ready"]:
                entry["callable"](**args)   # 占位桩：显式未就绪（M4-6/M3-7 文案优先）
            r = validate_and_call(name, args)
        except ToolError as e:
            error = "%s: %s" % (type(e).__name__, e)
            summaries.append("执行 step %d/%d tool=%s → rows=0｜error=%s" % (idx + 1, n_total, name, error[:80]))
            break
        except Exception as e:
            error = "未预期 %s: %s" % (type(e).__name__, e)
            summaries.append("执行 step %d/%d tool=%s → rows=0｜error=%s" % (idx + 1, n_total, name, error[:80]))
            break
        rows = (r.get("results") or r.get("rows") or []) if isinstance(r, dict) else []
        if rows:
            last_rows = list(rows)
        accumulated.extend(rows)
        summaries.append("执行 step %d/%d tool=%s → rows=%d" % (idx + 1, n_total, name, len(rows)))
        # ② M4-6：成功且确实产出文件 → 迁移 已确认→已导出；失败分支绝不执行此段
        if name == "export_report" and isinstance(r, dict) and r.get("exported") is True:
            chained = dict(state)
            chained["trace"] = _chain_trace(state, summaries)
            try:
                export_delta = exports.mark_exported(
                    chained, reason="导出成功：%s（%s）"
                    % (r.get("stored_name"), r.get("report_source")))
            except StateTransitionError as e:      # 理论上已被 ① 挡住，防御性显式失败
                error = "StateTransitionError: %s" % e
                summaries.append("执行 step %d/%d tool=%s → rows=0｜error=%s" % (idx + 1, n_total, name, error[:80]))
                break
            export_status = export_delta["status"]
            export_trace = export_delta["trace"]

        last_args = args
        if n_total == 1:
            single_r, single_name = r, name

    if n_total == 1 and start == 0 and error is None:
        # 单步不变式：与 M3-4 逐字一致（tool_result 原样透传上游键 + sufficient）
        wrapped = {"tool": single_name}
        if isinstance(single_r, dict):
            wrapped.update(single_r)
        else:
            wrapped["data"] = single_r
        wrapped["sufficient"] = is_sufficient(single_r)
        result = wrapped
        end_index = n_total
    else:
        results = last_rows or accumulated
        result = {"tool": (steps[min(start + executed - 1, n_total - 1)] or {}).get("tool") or "",
                  "count": len(results),
                  "degraded": len(results) == 0,
                  "sufficient": (error is None and len(results) > 0),
                  "steps_executed": executed,
                  "results": results}
        if error:
            result["error"] = error
        end_index = (start + executed - 1) if error else n_total

    out = {"tool_name": (steps[start] or {}).get("tool") or state.get("tool_name") or "",
           "tool_args": last_args or dict((steps[start] or {}).get("args") or {}),
           "tool_result": result,
           "step_index": end_index,
           "trace": export_trace or _chain_trace(state, summaries)}
    if export_status is not None:
        out.setdefault("status", export_status)   # M4-6：导出成功迁移 已导出（随 delta 带出）
    return out