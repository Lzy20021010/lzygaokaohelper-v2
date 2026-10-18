# -*- coding: utf-8 -*-

"""M4-6 · 导出前置守卫与状态迁移（唯一副作用工具 export_report 的配套）。

- assert_can_export：仅 已确认 可导出（不可跳变，复用 statemachine 白名单语义）；
- assert_plan_scope：plan 归属当前会话考生（单次只读查询，禁 N+1）；
- mark_exported：迁移 已确认→已导出 的**唯一出口**（经 statemachine.transition，
  node='tool_exec' 留痕）。文件未生成成功绝不调用（失败不回退、不伪造）。
"""

from .state import STATUS_CONFIRMED, STATUS_EXPORTED
from . import statemachine as sm


class ExportPreconditionError(RuntimeError):
    """导出前置不满足（非 已确认 / 归属不符）。调用方须转成 ToolError 文案。"""


def assert_can_export(state):
    status = state.get("status") or "未设置"
    if status != STATUS_CONFIRMED:
        raise ExportPreconditionError(
            "导出前置未满足：方案状态=%s（须 已确认）" % status)


def assert_plan_scope(state, plan_id):
    sid = state.get("student_id")
    if sid is None:
        return
    from workflow.models import Plan
    owner = (Plan.objects
             .values_list('student_id', flat=True)
             .filter(id=plan_id).first())
    if owner is None:
        raise ExportPreconditionError("plan_id=%s 不存在" % (plan_id,))
    if int(owner) != int(sid):
        raise ExportPreconditionError(
            "plan_id=%s 不属于当前会话考生（student_id=%s）" % (plan_id, sid))


def mark_exported(state, reason):
    """迁移 已确认→已导出，返回 delta（含 status + trace 留痕）。"""
    return sm.transition(state, STATUS_EXPORTED, reason=reason, node='tool_exec')
