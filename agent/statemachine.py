# -*- coding: utf-8 -*-

"""M3-5 · 状态机流转（FR-3.5，M3 实施方案 §3.4：不可跳变 + 写库前置守卫）。

四态白名单（不新增第 5 状态，复用 agent.state 常量）：

    未设置 ──(仅初始化)──► 待生成
    待生成 ──► 待确认 ｜ 待生成（幂等保持，assemble 复核置位）
    待确认 ──► 已确认 ｜ 待生成（退回）
    已确认 ──► 已导出
    已导出 ──► ∅（终态，不可再迁）

🔴 非法 (src, dst) 必抛 StateTransitionError（不静默放行、不吞异常）；
🔴 迁移到 已确认 前置：require_confirm is True 且 confirmed_by 非空（写库守卫）；
🔴 assert_can_write：任何写库动作前必须调用（M3-6/M3-9 消费），非 已确认 必抛。

幂等口径（§6.1 首点"dst==src→True"若全域放开，将得到 9 个允许格且"已导出"行
不封闭——与 §八-2「恰 6 格允许」、§八-5「终态全拒」硬冲突；故**唯一真源＝TRANSITIONS
白名单表**，幂等保持仅 待生成→待生成 一格显式在表）。

状态随会话存 AgentState：无新表/无模型/无迁移；跨请求持久化属 M4。
"""

from .state import (
    STATUS_CONFIRMED,
    STATUS_EXPORTED,
    STATUS_PENDING_CONFIRM,
    STATUS_PENDING_GENERATION,
    append_trace,
)

UNSET = None
UNSET_LABEL = "未设置"


class StateTransitionError(RuntimeError):
    """非法状态迁移（不可跳变）/ 写库前置未满足。"""


TRANSITIONS = {
    STATUS_PENDING_GENERATION: {STATUS_PENDING_CONFIRM, STATUS_PENDING_GENERATION},
    STATUS_PENDING_CONFIRM:    {STATUS_CONFIRMED, STATUS_PENDING_GENERATION},
    STATUS_CONFIRMED:          {STATUS_EXPORTED},
    STATUS_EXPORTED:           frozenset(),
}
TERMINAL_STATUSES = frozenset({STATUS_EXPORTED})

ALL_STATUSES = (
    STATUS_PENDING_GENERATION,
    STATUS_PENDING_CONFIRM,
    STATUS_CONFIRMED,
    STATUS_EXPORTED,
)


# 展示序（agent_state --matrix 行序，固定；未设置 在首位）
STATE_LABEL_ORDER = (UNSET_LABEL,) + ALL_STATUSES


def initial_status():
    """工作起点（四态内的 待生成；M3 方案未定义前置态，不新增第 5 态）。"""
    return STATUS_PENDING_GENERATION


def can_transition(src, dst):
    """白名单判定：未设置 只能初始化到 待生成；终态一律 False；其余查表。"""
    if src is None or src == "":
        return dst == initial_status()
    if src in TERMINAL_STATUSES:
        return False
    return dst in TRANSITIONS.get(src, set())


def _check_confirm_guard(state, src, dst):
    """写库前置守卫：迁移到 已确认 必须 require_confirm=True 且 confirmed_by 非空。"""
    if dst != STATUS_CONFIRMED or src == dst:
        return
    require = state.get("require_confirm")
    confirmed_by = state.get("confirmed_by")
    if require is not True or confirmed_by in (None, ""):
        raise StateTransitionError(
            "确认前置未满足：迁移到 已确认 需 require_confirm=True 且 confirmed_by 非空"
            "（当前 require_confirm=%r confirmed_by=%r）" % (require, confirmed_by))


def transition(state, dst, *, reason="", node="statemachine"):
    """执行迁移并返回 state delta（{"status", "trace"}）；每次成功迁移写 trace 留痕。

    src 取 state['status']（未设置→None，仅允许初始化）；非法迁移/守卫不过 →
    StateTransitionError（先于任何状态/留痕变更抛出，绝不静默覆盖）。
    """
    src = state.get("status") or None
    if not can_transition(src, dst):
        raise StateTransitionError("非法状态迁移：%s → %s（不可跳变）" % (src or UNSET_LABEL, dst))
    _check_confirm_guard(state, src, dst)
    if src is None:
        summary = "状态 %s→%s" % (UNSET_LABEL, dst)
    elif dst == src:
        summary = "状态保持 %s" % dst
    else:
        summary = "状态 %s→%s" % (src, dst)
    if reason:
        summary = "%s｜%s" % (summary, reason)
    return {"status": dst, "trace": append_trace(state, node, summary)}


def assert_can_write(state):
    """写库前置守卫（M3-6/M3-9 的任何写库动作前必须调用）：仅 已确认 放行。"""
    src = state.get("status") or None
    if src != STATUS_CONFIRMED:
        raise StateTransitionError("写库前置未满足：当前状态=%s（仅 已确认 可写库）"
                                   % (src or UNSET_LABEL))
    return None