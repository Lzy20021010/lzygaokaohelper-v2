# -*- coding: utf-8 -*-

"""assemble 节点（M3-4 最小更新）：tool_result → candidates/sources/answer 透传。

本步**不引入**梯度/排序/概率组装（归后续步骤）；status 仍置 待生成（状态机归 M3-5）。
🔴 不编造：空候选/degraded → 显式降级文案（优先透传上游 message）；有 error → 带出摘要。
"""

from ..state import AgentState, NODE_ASSEMBLE, STATUS_PENDING_GENERATION, append_trace


def _row_source(row):
    src = row.get("source") if isinstance(row, dict) else None
    return src if isinstance(src, dict) and src else None


def assemble_node(state: AgentState) -> dict:
    tr = state.get("tool_result") or {}
    error = tr.get("error")
    if error:
        candidates, sources = [], []
        answer = "执行未成功：%s（系统不编造结果）" % str(error)[:200]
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
    summary = "组装：candidates=%d sources=%d" % (len(candidates), len(sources))
    return {"candidates": candidates, "sources": sources,
            "answer": answer, "status": STATUS_PENDING_GENERATION,
            "trace": append_trace(state, NODE_ASSEMBLE, summary)}