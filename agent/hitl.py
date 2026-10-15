# -*- coding: utf-8 -*-

"""M3-6 · HITL 人工确认门（FR-3.6，M3 实施方案 §3.5）。

导出：HITLError / build_pending_write / approve / reject。
- build_pending_write：hitl_gate 产出的**只读**待写入清单（候选行数/溯源数/样例引用/
  目标考生与方案名）；本模块**绝不执行任何写动作**——唯一落库动作（batch_fill→Plan）
  归 M3-9，且其前必须先过 statemachine.assert_can_write。
- approve/reject：一律经 statemachine.transition（不直写 status）；
  非 待确认 调确认/退回 → HITLError（不静默）；**二次确认**（已确认）交由白名单
  拦截 → StateTransitionError（不可跳变，§八-6 口径，与 §6.2 前置校验的合取实现）；
  确认/退回均写审计 trace（确认人 id / 退回原因）。
"""

from .state import (
    STATUS_CONFIRMED,
    STATUS_PENDING_CONFIRM,
    STATUS_PENDING_GENERATION,
)
from .statemachine import transition

UNSET_LABEL = "未设置"


class HITLError(RuntimeError):
    """HITL 前置不满足（非 待确认 状态调用 确认/退回）。"""


def _candidate_citation(row):
    """单候选行的引用摘要（citation 优先；缺则按溯源键拼装；绝不编造）。"""
    if not isinstance(row, dict):
        return "候选行"
    cite = row.get("citation")
    if cite:
        return str(cite)
    parts = [row.get("university_name"), row.get("major_name"),
             ("%s年" % row["admission_year"]) if row.get("admission_year") else None]
    parts = [str(p) for p in parts if p]
    return " · ".join(parts) if parts else "候选行"


def build_pending_write(state):
    """待写入清单（只读摘要；无副作用、无写库）。"""
    steps = state.get("plan_steps") or []
    plan_name = "未命名方案"
    for st in steps:
        if (st or {}).get("tool") == "batch_fill":
            plan_name = ((st.get("args") or {}).get("plan_name")) or plan_name
            break
    candidates = list(state.get("candidates") or [])
    return {
        "student_id": state.get("student_id"),
        "plan_name": plan_name,
        "tool": state.get("tool_name") or (steps[0].get("tool") if steps else "") or "",
        "candidates_count": len(candidates),
        "sources_count": len(state.get("sources") or []),
        "sample_citations": [_candidate_citation(r) for r in candidates[:3]],
        "note": "候选行待写入清单（未落库）；确认后由 M3-9 执行唯一写库动作",
    }


def approve(state, confirmed_by):
    """人工确认：待确认→已确认（经状态机；守卫强制 require_confirm+confirmed_by）。

    前置：status 必须为 待确认；否则：
      - status=已确认（二次确认）→ 交由白名单抛 StateTransitionError（不可跳变）；
      - 其余（待生成/已导出/未设置）→ HITLError（前置不满足）。
    🔴 不写库：仅状态迁移 + 审计 trace。落库归 M3-9（须 assert_can_write 放行）。
    """
    src = state.get("status") or None
    if src != STATUS_PENDING_CONFIRM:
        if src != STATUS_CONFIRMED:
            raise HITLError("确认前置不满足：当前状态=%s（仅 待确认 可确认）" % (src or UNSET_LABEL))
        # 二次确认：不在此拦截，由 statemachine 白名单给出 StateTransitionError（§八-6）
    state2 = dict(state)
    state2["confirmed_by"] = confirmed_by
    delta = transition(state2, STATUS_CONFIRMED,
                       reason="人工确认 by %s" % confirmed_by, node="hitl_confirm")
    return {"confirmed_by": confirmed_by, **delta}


def reject(state, reason=""):
    """退回：待确认→待生成（可改条件重跑）；清 require_confirm；审计留痕。"""
    src = state.get("status") or None
    if src != STATUS_PENDING_CONFIRM:
        raise HITLError("退回前置不满足：当前状态=%s（仅 待确认 可退回）" % (src or UNSET_LABEL))
    delta = transition(state, STATUS_PENDING_GENERATION,
                       reason=("退回：%s" % reason) if reason else "退回修改",
                       node="hitl_reject")
    return {"require_confirm": False, **delta}