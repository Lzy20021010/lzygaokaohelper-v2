# -*- coding: utf-8 -*-

"""M3-9 · 场景驱动 + 唯一落库（FR-3.9，M3 收敛目标：方案 §一）。

导出：ScenarioError / build_plan_content / commit_plan / run_demo。
- build_plan_content：candidates → Plan.content（顶层键对齐 PlanGenerator 既有输出：
  source/student_id/optimal_plan/gradient_distribution/ungraded_count/total_slots/
  generated_at）；🔴 纯函数只读、**只填候选行实际存在的键**（缺项不占位不臆造）、
  **不含 success_rate**（CR-004 全量移除口径）；probability 为兼容展示字段可保留。
- commit_plan：🔴 **全项目唯一 Plan 写入口**——写库前必须先过
  statemachine.assert_can_write（非 已确认 必抛）；空候选拒写（不落空壳）；
  类型白名单 AI/CS/SD；方案名四级回退、超 50 截断（Plan.name max_length）；
  **不迁移 已导出**（导出归 M4-6，不伪造终态）；本函数写库临界区由 M3-10 `locking.plan_lock` 保护（仅 create 进锁；抢不到锁立即 PlanLockError）。
- run_demo：跑图 → 人工确认/退回 → （仅确认后）commit_plan。🔴 不自动确认。
"""

import logging

from django.utils import timezone

from . import hitl
from .state import STATUS_PENDING_GENERATION
from .statemachine import assert_can_write

logger = logging.getLogger(__name__)

ALLOWED_PLAN_TYPES = ("AI", "CS", "SD")

# optimal_plan 项直接取候选行的键（只填存在者）；梯度四键取自 row["gradient"] 子字典
_ROW_KEYS = ("admission_data_id", "admission_major_id", "university_name", "major_name",
             "admission_year", "exam_type", "candidate_type_display", "citation")
_GRADIENT_KEYS = ("gradient", "gradient_label", "probability", "score_gap")
_BAND_LABELS = {"rush": "冲刺", "stable": "稳妥", "safe": "保底"}


class ScenarioError(RuntimeError):
    """场景层错误（无候选拒写 / 考生不存在 / 方案名非法等）。"""


def build_plan_content(state):
    """candidates → Plan.content（纯函数、只读；缺失不编造）。"""
    rows = list(state.get("candidates") or [])
    optimal = []
    band_counts = {"rush": 0, "stable": 0, "safe": 0}
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        item = {"volunteer_index": i + 1}
        for k in _ROW_KEYS:
            if k in row:
                item[k] = row[k]
        g = row.get("gradient")
        if isinstance(g, dict):
            for k in _GRADIENT_KEYS:
                if k in g:
                    item[k] = g[k]
        elif "gradient" in row:
            item["gradient"] = row["gradient"]
        band = item.get("gradient")
        if band in band_counts:
            band_counts[band] += 1
        optimal.append(item)

    total = len(optimal)
    dist = {}
    for band, label in _BAND_LABELS.items():
        c = band_counts[band]
        dist[band] = {"count": c, "label": label,
                      "percentage": round(c / total * 100, 2) if total else 0.0}
    ungraded = total - sum(band_counts.values())
    return {
        "source": "agent",                       # 产出方标记（与 PlanGenerator 路径区分，可审计）
        "student_id": state.get("student_id"),
        "optimal_plan": optimal,
        "gradient_distribution": dist,
        "ungraded_count": ungraded,
        "total_slots": total,
        "generated_at": timezone.now().isoformat(),
    }


def _resolve_plan_name(state, plan_name):
    if plan_name:
        return str(plan_name)[:50]
    pw = state.get("pending_write") or {}
    if pw.get("plan_name") and pw["plan_name"] != "未命名方案":
        return str(pw["plan_name"])[:50]
    for st in state.get("plan_steps") or []:
        if (st or {}).get("tool") == "batch_fill":
            arg = (st.get("args") or {}).get("plan_name")
            if arg:
                return str(arg)[:50]
    return ("AI方案-" + timezone.now().strftime("%Y%m%d-%H%M%S"))[:50]


def commit_plan(state, *, plan_type="AI", plan_name=None):
    """唯一写库动作：先 assert_can_write（HITL 铁律），空候选拒写；不改 status（已导出归 M4-6）。"""
    from workflow.models import Plan, Student

    assert_can_write(state)                                   # 🔴 先于任何写库（非 已确认 必抛）
    if plan_type not in ALLOWED_PLAN_TYPES:
        raise ScenarioError("方案类型非法：%r（仅 %s）" % (plan_type, "/".join(ALLOWED_PLAN_TYPES)))
    rows = list(state.get("candidates") or [])
    if not rows:
        raise ScenarioError("无候选行，拒绝写入空方案")            # 🔴 不落空壳
    sid = state.get("student_id")
    if sid is None:
        raise ScenarioError("缺少 student_id，无法定位考生")
    try:
        student = Student.objects.get(id=int(sid))
    except (Student.DoesNotExist, TypeError, ValueError):
        raise ScenarioError("student_id=%s 不存在" % sid)
    name = _resolve_plan_name(state, plan_name)
    content = build_plan_content(state)      # 只读、锁外构建（§6.2：仅 create 进锁）
    from .locking import plan_lock            # M3-10：仅写路径加锁
    with plan_lock(sid):
        plan = Plan.objects.create(student=student, name=name, type=plan_type,
                                   content=content, is_final=False)
    logger.info("M3-9 唯一落库完成 plan_id=%s name=%s rows=%s", plan.id, plan.name, len(rows))
    return {"plan_id": plan.id, "plan_name": plan.name}


def run_demo(user_input, *, student_id=None, consultant_id=None,
             approve=False, reject_reason=None, dry_run=False):
    """场景驱动：跑图 → 确认/退回 →（仅确认后）落库。决策缺省=停在 待确认 不写库。"""
    from .graph import get_graph

    initial = {
        "user_input": user_input,
        "status": STATUS_PENDING_GENERATION,
        "trace": [],
        "dry_run": bool(dry_run),
        "simulate_insufficient": False,
    }
    if student_id is not None:
        initial["student_id"] = student_id
    if consultant_id is not None:
        initial["consultant_id"] = consultant_id

    final = get_graph().invoke(initial)
    decision = "none"
    plan = None
    if approve:
        if consultant_id is None:
            raise ScenarioError("approve 需 consultant_id 非空（HITL：确认人必须真实）")
        decision = "approve"
        final = {**final, **hitl.approve(final, consultant_id)}
        plan = commit_plan(final)
    elif reject_reason is not None:
        decision = "reject"
        final = {**final, **hitl.reject(final, reject_reason)}
    return {"final": final, "decision": decision, "plan": plan}