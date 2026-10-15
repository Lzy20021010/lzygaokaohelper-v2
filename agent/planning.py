# -*- coding: utf-8 -*-

"""M3-4 · 任务规划与重规划策略（FR-3.4，M3 实施方案 §3.3/§3.4）。

导出：build_plan / replan / is_sufficient / extract_criteria / PlanningError。
- build_plan：LLM 多 tool_calls 直通 → 复合指令规则拆分 → 单步直通；上限 MAX_STEPS；
- replan：确定性按序放宽（top_k → 年份 → 大类→专业名 → query-only 兜底），
  放宽策略序号由 trace 中 planner 再入次数推导——**同一步骤至多放宽一次**、不重复；
  无可放宽项返回原步骤（**不报错**，由 MAX_REPLANS 终止，graph 已保护）；
- is_sufficient：检索类看 degraded/count；其余无 error 即 True；空/error → False；
- extract_criteria：tool_args 仅留 RAG 白名单 16 键子集（criteria 为留痕通道，
  执行一律消费 tool_args 原键）。
🔴 零写库、零随机、不直接 import LLM SDK（映射经 M3-3）；不新增步骤之外的动作。
"""

import copy
import json
import logging
import re

from django.conf import settings

logger = logging.getLogger(__name__)

MAX_RELAX_STRATEGIES = 4


class PlanningError(RuntimeError):
    """规划层兜底异常（常规路径已内部降级，不向图抛出）。"""


# RAG criteria 白名单 16 键（rag/retrieval/sql_recall.py 实测；与 M3-2 口径一致）
_CRITERIA_KEYS = frozenset({
    "admission_year", "exam_type", "candidate_type", "target_region",
    "admission_major_code", "university_id", "major_id", "project_code",
    "major_category", "education_level", "school_nature", "region",
    "university_name", "major_name", "major_direction", "project_name",
})

TOOL_LABELS = {
    "search_colleges": "检索院校候选",
    "search_majors": "检索专业候选",
    "filter_by_region": "按院校所在省过滤",
    "batch_fill": "组装候选志愿行",
    "calc_gradient": "单条梯度",
    "export_report": "导出方案报告",
    "wps_kb_query": "知识库问答",
}

_COMPOUND_SPLIT = re.compile(r"先|然后|接着|；|;|，再")


def extract_criteria(tool_args):
    """tool_args → criteria（仅白名单 16 键子集；year/query/top_k 等非白名单键剔除）。"""
    if not isinstance(tool_args, dict):
        return {}
    return {k: v for k, v in tool_args.items() if k in _CRITERIA_KEYS}


def _max_steps():
    return int(settings.AGENT_CONFIG.get("MAX_STEPS", 8))


def _step(tool, args):
    return {"tool": tool, "args": dict(args or {}), "label": TOOL_LABELS.get(tool, tool)}


def _segments(text):
    parts = [p.strip("，, 。.、 ") for p in _COMPOUND_SPLIT.split(text or "")]
    return [p for p in parts if len(p) >= 2]


def build_plan(state):
    """state → plan_steps（列表；≤ MAX_STEPS）。非法步骤丢弃并计数留日志（trace 由节点负责）。"""
    from .tools import TOOL_REGISTRY, validate_args

    steps = []
    dropped = 0
    raw = state.get("raw") or {}
    tcs = raw.get("tool_calls") or []
    if len(tcs) >= 2:                      # LLM 多调用直通（M3 方案 §3.3 复合指令）
        for tc in tcs:
            name = (tc or {}).get("name") or ""
            if name not in TOOL_REGISTRY:
                dropped += 1
                continue
            try:
                schema = dict(TOOL_REGISTRY[name]["json_schema"])
                schema["required"] = []    # 与 M3-3 映射阶段同口径（执行阶段严校验必填）
                args = validate_args(schema, json.loads((tc or {}).get("arguments") or "{}"))
            except Exception as e:
                dropped += 1
                logger.info("多步计划丢弃非法步骤 tool=%s 原因=%s", name, e)
                continue
            steps.append(_step(name, args))
        if dropped:
            logger.info("多步计划共丢弃 %d 条非法步骤", dropped)
    if not steps:
        segs = _segments(state.get("user_input") or "")
        if len(segs) >= 2:                 # 复合指令规则拆分
            from .function_calling import map_tool_call
            use_llm = not bool(state.get("dry_run"))
            for seg in segs:
                try:
                    mapped = map_tool_call(seg, student_id=state.get("student_id"),
                                           use_llm=use_llm)
                except Exception as e:
                    logger.info("复合拆分某段映射失败丢弃：%s", e)
                    continue
                steps.append(_step(mapped["tool_name"], mapped["tool_args"]))
    if not steps:                          # 单步直通（intent 已映射）
        name = state.get("tool_name") or ""
        if name:
            steps = [_step(name, state.get("tool_args") or {})]
    return steps[:_max_steps()]


def _planner_done(state):
    """此前 planner 已进次数（重规划再入时 ≥1；不含本次）。"""
    return sum(1 for e in (state.get("trace") or []) if e.get("node") == "planner")


def _relax_topk_ok(a):
    tk = a.get("top_k")
    from .tools import MAX_TOP_K
    return (isinstance(tk, int) and not isinstance(tk, bool)
            and 0 < tk < MAX_TOP_K)


def _relax_topk_do(a):
    from .tools import MAX_TOP_K
    a["top_k"] = min(int(a["top_k"]) * 2, MAX_TOP_K)


def _relax_year_ok(a):
    return ("year" in a) or ("admission_year" in a)


def _relax_year_do(a):
    a.pop("year", None)
    a.pop("admission_year", None)


def _relax_category_ok(a):
    return "major_category" in a


def _relax_category_do(a):
    a["major_name"] = a.pop("major_category")


def _relax_query_only_ok(a):
    return "query" in a and any(k != "query" for k in a)


def _relax_query_only_do(a):
    q = a.get("query")
    a.clear()
    if q is not None:
        a["query"] = q


# 放宽策略按序（§6.3.3）；pos=再入次数-1，保证同一步骤至多放宽一次、确定不复用
_RELAX = (
    ("top_k 提升", _relax_topk_ok, _relax_topk_do),
    ("移除年份约束", _relax_year_ok, _relax_year_do),
    ("大类降级为专业名", _relax_category_ok, _relax_category_do),
    ("放宽为仅 query 最泛检索", _relax_query_only_ok, _relax_query_only_do),
)


def replan(state):
    """当前 plan_steps → 放宽后的新步骤（deepcopy，不原地改）。

    从策略序号 pos=（planner 再入次数-1）起**向后**找首个可应用项；全部不可应用
    → 返回原步骤（"无可放宽项"由调用方在 trace 说明）；绝不新增写类工具步骤。
    """
    steps = copy.deepcopy(list(state.get("plan_steps") or []))
    if not steps:
        return steps
    pos = max(_planner_done(state) - 1, 0)
    if pos >= len(_RELAX):
        return steps
    for name, ok, do in _RELAX[pos:]:
        changed = False
        for st in steps:
            args = st.get("args") or {}
            if ok(args):
                do(args)
                st["args"] = args
                changed = True
        if changed:
            logger.info("重规划放宽应用：%s", name)
            return steps
    return steps


def is_sufficient(tool_result):
    """充足性判定（§6.3.4）。"""
    if not isinstance(tool_result, dict) or not tool_result:
        return False
    if tool_result.get("error"):
        return False
    if "degraded" in tool_result or "count" in tool_result:
        if tool_result.get("degraded") is True:
            return False
        try:
            return int(tool_result.get("count") or 0) > 0
        except (TypeError, ValueError):
            return False
    return True