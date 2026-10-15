# -*- coding: utf-8 -*-

"""M3-2 · Agent 工具层出口：7 工具定义 + 注册（TOOL_REGISTRY）。

注册表顺序（M3 实施方案 §3.6）：
    search_colleges → search_majors → filter_by_region → batch_fill
    → calc_gradient → export_report → wps_kb_query
本步＝"定义＋注册＋CLI 探针"：tool_exec 节点与进图执行属 M3-3/M3-4
（M3-1 交付的 graph.py / state.py / agent_smoke 保持现状不动）。
真实 5 工具只读对接上游服务层；wps_kb_query（M3-7）/ export_report（M4-6）
契约注册、ready=False。
"""

from .base import (MAX_TOP_K, ToolError, ToolNotReadyError, validate_and_call,
                   validate_args, wrap_tool)
from .rag_tools import filter_by_region, search_colleges, search_majors
from .plan_tools import batch_fill, calc_gradient, export_report
from .wps_tool import wps_kb_query

TOOL_REGISTRY = {
    "search_colleges": search_colleges.tool_entry,
    "search_majors": search_majors.tool_entry,
    "filter_by_region": filter_by_region.tool_entry,
    "batch_fill": batch_fill.tool_entry,
    "calc_gradient": calc_gradient.tool_entry,
    "export_report": export_report.tool_entry,
    "wps_kb_query": wps_kb_query.tool_entry,
}

__all__ = [
    "TOOL_REGISTRY", "ToolError", "ToolNotReadyError",
    "validate_args", "validate_and_call", "wrap_tool", "MAX_TOP_K",
]