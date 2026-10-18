# -*- coding: utf-8 -*-

"""assemble 节点（M3-4 最小更新；M3-5 起 status 置位经状态机幂等保持）。

candidates/sources/answer 透传（梯度/排序归后续）；status 经
statemachine.transition 复核置位（待生成→待生成 幂等；若上游把状态弄成其它值，
此处**显式抛 StateTransitionError** 而非静默覆盖——不可跳变的意义）。
🔴 不编造：空候选/degraded → 显式降级文案（优先透传上游 message）；有 error → 带出摘要。
"""

from ..state import (AgentState, NODE_ASSEMBLE, STATUS_CONFIRMED, STATUS_EXPORTED,
                   STATUS_PENDING_GENERATION, append_trace)


def _row_source(row):
    src = row.get("source") if isinstance(row, dict) else None
    return src if isinstance(src, dict) and src else None


def assemble_node(state: AgentState) -> dict:
    from .. import statemachine as sm

    tr = state.get("tool_result") or {}
    error = tr.get("error")
    exported = bool(tr.get("exported"))   # M4-6：导出结果识别
    if error:
        candidates, sources = [], []
        answer = "执行未成功：%s（系统不编造结果）" % str(error)[:200]
    elif exported:
        candidates, sources = [], []
        answer = tr.get("message") or "已生成导出件（%s）" % tr.get("download_name", "")
    else:
        candidates = list(tr.get("results") or tr.get("rows") or [])
        seen, keys = [], set()
        for row in candidates:
            src = _row_source(row)
            if src is not None:
                k = tuple(sorted((str(a), str(b)) for a, b in src.items()))
                if k not in keys:
                    keys.add(k)
                    seen.append(src)
        sources = seen
        if tr.get("degraded") is True or not candidates:
            answer = tr.get("message") or "未检索到匹配结果（系统不编造；请调整条件或转人工核实）"
        else:
            cites = []
            for r in candidates[:3]:
                c = r.get("citation") or r.get("university_name") or r.get("plan_name") or "候选行"
                cites.append(str(c))
            answer = "检索到 %d 条候选（含引用溯源）：%s" % (len(candidates), " / ".join(cites))
            if len(candidates) > 3:
                answer += " ……"
    if exported:
        summary = "组装：导出件 %s（%s）" % (tr.get("download_name") or tr.get("stored_name") or "", tr.get("report_source") or "excel")
    else:
        summary = "组装：candidates=%d sources=%d" % (len(candidates), len(sources))
    # M3-5：幂等复核置位经状态机（非法上游状态在此显式抛错）
    delta = {
        "candidates": candidates,
        "sources": sources,
        "answer": answer,
    }
    if state.get("status") in (STATUS_EXPORTED, STATUS_CONFIRMED):   # M4-6：终态/CLI 种子态不迁移（→待生成 非法；已确认+前置拒绝为合法探针流）
        delta["trace"] = append_trace(state, NODE_ASSEMBLE, summary)
    else:
        delta.update(sm.transition(state, STATUS_PENDING_GENERATION, reason=summary,
                                   node=NODE_ASSEMBLE))
    return delta