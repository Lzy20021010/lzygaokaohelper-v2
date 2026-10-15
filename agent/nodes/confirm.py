# -*- coding: utf-8 -*-

"""hitl_gate 节点（M3-1 占位；M3-5 起 status 置位经状态机）。

require_confirm=True 保留；status 经 statemachine.transition（待生成→待确认 合法迁移，
非法上游状态将显式抛 StateTransitionError——不可跳变）。
🔴 本步仍**不阻塞、不写库、不迁移到 已确认**（真实人工确认与落库属 M3-6）。
"""

from ..state import AgentState, NODE_HITL, STATUS_PENDING_CONFIRM


def hitl_gate_node(state: AgentState) -> dict:
    from .. import statemachine as sm

    summary = "HITL 门占位：require_confirm=True（骨架不阻塞不写库）"
    delta = {"require_confirm": True}
    delta.update(sm.transition(state, STATUS_PENDING_CONFIRM, reason=summary, node=NODE_HITL))
    return delta