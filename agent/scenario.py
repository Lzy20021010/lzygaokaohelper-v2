# -*- coding: utf-8 -*-

"""M3-9 · 场景驱动 + 唯一落库（FR-3.9，M3 收敛目标：方案 §一）。

导出：ScenarioError / build_plan_content / commit_plan / run_demo。
- build_plan_content：candidates → Plan.content（顶层键对齐 PlanGenerator 既有输出：
  source/student_id/optimal_plan/gradient_distribution/ungraded_count/total_slots/
  generated_at）；🔴 纯函数只读、**只填候选行实际存在的键**（缺项不占位不臆造）、
  **不含 success_rate**（CR-004）；**不含 probability**（CR-006）。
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
from core_data.services.ref_data import (
    calc_ref_rank, calc_ref_score, load_year_data, row_combo)

logger = logging.getLogger(__name__)

ALLOWED_PLAN_TYPES = ("AI", "CS", "SD")

# B 方案 BE-2b：候选行可能只有 id，故统一由 _enrich_item 反查补齐 17 键。
# 保留下面的白名单仅用于「反查失败时的兜底搬运」（缺失不编造）。
_ROW_KEYS = ("admission_data_id", "admission_major_id", "university_name", "major_name",
             "admission_year", "exam_type", "candidate_type_display", "citation")
_FALLBACK_KEYS = _ROW_KEYS + ("project_code", "project_name", "province", "city",
                              "school_nature", "major_direction", "ref_rank", "ref_score")
_GRADIENT_KEYS = ("gradient", "gradient_label", "score_gap")
_BAND_LABELS = {"rush": "冲刺", "stable": "稳妥", "safe": "保底"}


class ScenarioError(RuntimeError):
    """场景层错误（无候选拒写 / 考生不存在 / 方案名非法等）。"""


def _pos_int(value):
    """'119155' -> 119155；''/None/'0' -> None（与 PlanGenerator._pos_int 同口径）。"""
    s = str(value).strip() if value is not None else ''
    if not s.isdigit():
        return None
    v = int(s)
    return v if v > 0 else None


def _enrich_item(item, am, student, exam_year):
    """B 方案 BE-2b：把一行补成 17 键统一 schema。

    🔴 与前缀：`am` 由 admission_major_id 反查得到（admission_code 已 select_related）。
    🔴 取数年份：`plan_y` 取 {Y}；`plan_prev` / `prev_*` / `ref_rank` 锚点取 {Y−1}；
       `ref_score` 分段表取 {Y}。Y = `student.admission_year`（**禁硬编码**）。
    🔴 反查不到（`am is None`）⇒ 保留原 item 不动，不补 null 占位、不删行。
    """
    if am is None:
        return item
    ac = am.admission_code
    university = ac.university
    y = exam_year or (int(ac.admission_year) if ac.admission_year else None)
    if y is None:
        return item

    d_y = load_year_data(am, y)
    d_prev = load_year_data(am, y - 1)

    stats = {}
    ref_rank = calc_ref_rank(
        (d_prev or {}).get('admission_rank'), _pos_int(getattr(student, 'rank', None)),
        str(student.exam_type), str(am.candidate_type), y, 'rank', stats=stats)
    ref_score = calc_ref_score(ref_rank, str(student.exam_type), str(am.candidate_type), y)
    if ref_score is None:
        ref_rank = None   # M5：ref_rank/ref_score 同生共死（分段表覆盖不到 ⇒ 成对落 null）

    item.update({
        'project_code': str(ac.project_code),
        'project_name': str(ac.project_name),
        'university_name': str(university.name),
        'province': str(university.region),
        'city': str(university.city),
        'school_nature': str(university.school_nature) if university.school_nature else None,
        'candidate_type': str(am.candidate_type),
        'major_code': str(am.major_code),
        'major_name': item.get('major_name') or (
            str(am.major.major_name) if am.major else
            (str(am.major_direction) if am.major_direction else None)),
        'major_direction': str(am.major_direction) if am.major_direction else None,
        'plan_y': str((d_y or {}).get('planned_enrollment')) if (d_y or {}).get('planned_enrollment') else None,
        'plan_prev': str((d_prev or {}).get('planned_enrollment')) if (d_prev or {}).get('planned_enrollment') else None,
        'prev_highest': str((d_prev or {}).get('highest_score')) if (d_prev or {}).get('highest_score') else None,
        'prev_lowest': str((d_prev or {}).get('lowest_score')) if (d_prev or {}).get('lowest_score') else None,
        'prev_average': str((d_prev or {}).get('average_score')) if (d_prev or {}).get('average_score') else None,
        'prev_rank': str((d_prev or {}).get('admission_rank')) if (d_prev or {}).get('admission_rank') else None,
        'ref_rank': ref_rank,
        'ref_score': ref_score,
        'latest_rank': str((d_y or {}).get('admission_rank')) if (d_y or {}).get('admission_rank') else None,
        'admission_major_id': int(am.id),
        'admission_data_id': (d_y or {}).get('ad_id'),
    })
    item['_ref_k_used'] = stats.get('k_used')
    return item


def build_plan_content(state):
    """candidates → Plan.content（纯函数、只读；缺失不编造）。"""
    rows = list(state.get("candidates") or [])
    optimal = []
    band_counts = {"rush": 0, "stable": 0, "safe": 0}

    # B 方案 BE-2b：一次性取考生（rank / exam_type / candidate_type / admission_year）
    from workflow.models import Student
    from core_data.models import AdmissionMajorCode
    student = None
    sid = state.get("student_id")
    if sid:
        student = Student.objects.filter(pk=sid).first()
    exam_year = _pos_int(getattr(student, 'admission_year', None)) if student else None

    # 一次性预取本页所有 admission_major（禁逐行 N+1）
    am_ids = {r.get("admission_major_id") for r in rows
              if isinstance(r, dict) and r.get("admission_major_id")}
    am_map = {}
    if am_ids:
        for am in (AdmissionMajorCode.objects
                   .filter(id__in=am_ids)
                   .select_related('admission_code', 'admission_code__university', 'major')):
            am_map[am.id] = am

    ref_basis = {
        'schema_version': 2,
        'student_rank': _pos_int(getattr(student, 'rank', None)) if student else None,
        'exam_type': str(student.exam_type) if student else None,
        'candidate_type': str(student.candidate_type) if student else None,
        'data_year': exam_year or (int(state.get('admission_year')) if state.get('admission_year') else None),
        'k_used': None,
        'calc_at': timezone.now().isoformat(),
        'source': 'agent',
    }

    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            continue
        item = {"volunteer_index": i + 1}
        for k in _FALLBACK_KEYS:
            if k in row:
                item[k] = row[k]
        item = _enrich_item(item, am_map.get(row.get("admission_major_id")), student, exam_year)
        if ref_basis['k_used'] is None:
            ref_basis['k_used'] = (item.get('_ref_k_used'))
        item.pop('_ref_k_used', None)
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
        "ref_basis": ref_basis,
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