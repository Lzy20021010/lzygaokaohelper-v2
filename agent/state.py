# -*- coding: utf-8 -*-

"""M3-1 · Agent 编排状态定义（权威设计：M3 实施方案 §3.2/§3.4）。



本模块仅依赖标准库（M3-1 硬约束 #4：占位节点不得 import 上游业务模块或模型 SDK）。

"""

from datetime import datetime

from typing import TypedDict



# ---------------------------------------------------------------------------

# 状态机（与 ARCHITECTURE §六 / M3 实施方案 §3.4 一致）：不可跳变

#   待生成 → 待确认 → 已确认 → 已导出

# ---------------------------------------------------------------------------

STATUS_PENDING_GENERATION = "待生成"

STATUS_PENDING_CONFIRM = "待确认"

STATUS_CONFIRMED = "已确认"

STATUS_EXPORTED = "已导出"



# 节点名常量（与 graph.add_node 注册名严格一致）

NODE_INTENT = "intent"

NODE_PLANNER = "planner"

NODE_TOOL = "tool_exec"

NODE_ASSEMBLE = "assemble"

NODE_HITL = "hitl_gate"





class AgentState(TypedDict, total=False):

    """LangGraph 状态通道（M3 实施方案 §3.2 的 17 键骨架）。"""



    # 输入

    user_input: str          # 咨询师自然语言指令

    student_id: int          # 目标考生

    consultant_id: int       # 发起人（权限/审计）

    # 解析与规划

    intent: str              # 意图标签（search / batch_fill / gradient / qa / export …）

    criteria: dict           # 结构化检索条件（RAG 白名单 16 键子集）

    plan_steps: list         # 待执行步骤

    # 执行

    tool_name: str

    tool_args: dict

    tool_result: dict

    candidates: list         # 候选志愿行（含 source/citation）

    # 状态机 / HITL

    status: str              # 待生成 / 待确认 / 已确认 / 已导出

    require_confirm: bool

    confirmed_by: int        # None 表示未确认（total=False 下缺省即未确认）

    # 输出与可观测

    answer: str              # 面向咨询师的回答（带引用）

    sources: list            # reply_sources（溯源）

    trace: list              # 节点轨迹 [{node, ts, summary}] → 可观测


    # M4-5 可观测：每次 LLM 调用一条 {source, model, input/output/total_tokens, latency_ms}


    # 🔴 必须在此声明，未声明的键会被 langgraph 状态图丢弃（见本文件 simulate_insufficient 上方注释）


    usage: list


    error: str

    # 🔴 M3-1 冒烟专用输入通道（agent_smoke --insufficient 置 True；

    #    不在 §3.2 十七键内，但必须为已声明通道，否则 langgraph 状态图丢弃/报错。

    #    M3-2 工具层接入后由真实工具结果取代。）

    simulate_insufficient: bool


    # M3-4 离线/真机门：True = 不调 LLM、不执行真实工具（agent_smoke 与 PM 确定性验收用）；

    #    False/缺省 = 真机路径。

    dry_run: bool

    # M3-4 FC 透传通道：intent 存 map_tool_call 的 raw（{content, tool_calls}；规则降级为

    #    空壳）——planning.build_plan 的 LLM 多调用直通消费此键（M3-4 §6.3.2-1）。

    raw: dict


    # M3-6 HITL：hitl_gate 产出的待写入清单（只读摘要；不含任何写动作）。

    pending_write: dict


    # M3-9 多步执行游标：tool_exec 内部推进；终值为已执行步骤数（可观测）。

    step_index: int





def append_trace(state, node, summary, usage=None, prompt=None):

    """返回**新的** trace 列表（不原地修改）。每条 {node, ts, summary}，顺序与图一致。

 

    M4-5：usage=None 时条目与 HEAD 逐字节相同；非 None 时加第 4 键 "usage"（仅 LLM 路径）。

    M4-4：prompt 非 None 时追加 "prompt" 键（归因串 <prompt_id>@<version>）；None 时不变。

    """

    entry = {

        "node": node,

        "ts": datetime.now().isoformat(timespec="seconds"),

        "summary": summary,

    }

    if usage is not None:

        entry["usage"] = usage

    if prompt is not None:

        entry["prompt"] = prompt

    return list(state.get("trace") or []) + [entry]


