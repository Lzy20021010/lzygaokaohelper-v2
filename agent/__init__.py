# -*- coding: utf-8 -*-

"""M3-1 · Agent 编排层包出口。

导出骨架三件套：AgentState / build_graph / get_graph（静态）。
M3-3 追加（**惰性导出**，PEP 562）：function_calling / llm 关键符号——
静态 `from .function_calling import …` 会在 Django app 装载期（populate 第一循环）
触发 models 预加载（AppRegistryNotReady），故名称在**首次属性访问**（app ready 后）
解析；对外 API 与提示词 §6.4 的符号集完全一致：
    FunctionCallError / MajorRouter / build_tool_specs / map_tool_call / run_function_call
    LLMUnavailable / call_with_tools / llm_available
"""
import importlib

from .state import AgentState
from .graph import build_graph, get_graph

_LAZY = {
    "FunctionCallError": "function_calling",
    "MajorRouter": "function_calling",
    "build_tool_specs": "function_calling",
    "map_tool_call": "function_calling",
    "run_function_call": "function_calling",
    "PlanLockError": "locking",
    "acquire_plan_lock": "locking",
    "plan_lock": "locking",
    "release_plan_lock": "locking",
    "ScenarioError": "scenario",
    "build_plan_content": "scenario",
    "commit_plan": "scenario",
    "run_demo": "scenario",
    "HITLError": "hitl",
    "approve": "hitl",
    "build_pending_write": "hitl",
    "reject": "hitl",
    "StateTransitionError": "statemachine",
    "assert_can_write": "statemachine",
    "can_transition": "statemachine",
    "transition": "statemachine",
    "build_plan": "planning",
    "is_sufficient": "planning",
    "replan": "planning",
    "LLMUnavailable": "llm",
    "call_with_tools": "llm",
    "llm_available": "llm",
}

__all__ = ["AgentState", "build_graph", "get_graph"] + sorted(_LAZY)


def __getattr__(name):
    mod_name = _LAZY.get(name)
    if mod_name is None:
        raise AttributeError("module %r has no attribute %r" % (__name__, name))
    module = importlib.import_module(".".join([__name__, mod_name]))
    value = getattr(module, name)
    globals()[name] = value          # 缓存，后续直取
    return value