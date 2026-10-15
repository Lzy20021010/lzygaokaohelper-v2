# -*- coding: utf-8 -*-

"""hitl_gate 节点（M3-1 占位 → M3-5 状态机 → M3-6 输出待写入清单）。

delta：require_confirm=True + **pending_write**（hitl.build_pending_write 只读清单）
+ status 经 statemachine.transition（待生成→待确认；非法上游状态显式抛错）。
🔴 仍不阻塞、不写库、不迁移到 已确认——确认/退回动作由 agent/hitl.approve/reject
经 CLI（agent_confirm）或上层会话承载（真实落库归 M3-9，须 assert_can_write）。
"""

from ..state import AgentState, NODE_HITL, STATUS_PENDING_CONFIRM


def hitl_gate_node(state: AgentState) -> dict:
    from .. import statemachine as sm
    from ..hitl import build_pending_write

    summary = "HITL 门占位：require_confirm=True（骨架不阻塞不写库）"
    delta = {
        "require_confirm": True,
        "pending_write": build_pending_write(state),   # 🔴 只读清单
    }
    delta.update(sm.transition(state, STATUS_PENDING_CONFIRM, reason=summary, node=NODE_HITL))
    return delta