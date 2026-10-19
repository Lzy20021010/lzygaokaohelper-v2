# -*- coding: utf-8 -*-

"""M3-3 · LLM 客户端封装 —— 全 agent 层**唯一**允许 import dashscope 的文件（§七 硬约束 4）。

只封装 文本 chat + tools（Function Calling），temperature=0 降随机利复现；
复用 M2-4 专属域名（dashscope_setup 唯一入口，不重写第二处）。

🔴 通道实证（M3-3 施工记录）：提示词 §四 指定的 Generation 文本生成路径在本业务空间
**专属域名上未挂载**（400 InvalidParameter "url error"，实测 2026-10-15）；本项目文本
chat 的既有可达面＝M2 起沿用的会话生成通道（QwenAnalyzer/RAG 同域同 key）。故
call_with_tools 走该可达面 + tools 参数（工具调用语义不变、消息仍纯文本、单点仍在本文件）。

无 key / 调用异常 / 非 200 / 响应结构异常 → 一律 LLMUnavailable（调用方据此**显式规则降级**，
不吞异常、不返回空冒充成功）。不封装 embedding、不封装多模态图片输入。
"""

import logging
import time

import dashscope
from django.conf import settings

from ai_analysis.services.dashscope_setup import setup_dashscope
from ai_analysis.services.llm_usage import extract_usage, record

logger = logging.getLogger(__name__)

setup_dashscope()   # 模块级复用：专属域名 base_http_api_url（M2-4 唯一权威设置点）


class LLMUnavailable(RuntimeError):
    """LLM 不可用（未配置 API key 或调用失败）；调用方据此走规则降级。"""


def llm_available():
    """API_KEY 非空即可用（存在性判断，不做网络探测——探测失败由 call 侧显式降级）。"""
    return bool(settings.ALIYUN_BAILIAN_CONFIG.get("API_KEY"))


def _pick(obj, key):
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


def _to_mm_content(content):
    """纯文本消息 → 会话通道要求的 content 列表形态（只装 text，无图片，语义不变）。"""
    return [{"text": content or ""}]


def _flatten_content(content):
    """响应 content（list[{'text':..}]/str/None）→ 纯文本 str（无内容→None）。"""
    if content is None:
        return None
    if isinstance(content, str):
        return content or None
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("text"):
                parts.append(str(item["text"]))
            elif isinstance(item, str):
                parts.append(item)
        joined = "".join(parts)
        return joined or None
    return str(content)


def call_with_tools(messages, tools, *, model=None, tool_choice=None):
    """带工具调用的文本 chat。

    入参 messages 为 OpenAI 风格 [{"role","content":str}]；内部转会话通道形态。
    返回 {"tool_calls": [{"name": str, "arguments": <json-str>}], "content": str|None}；
    arguments 保持 JSON 字符串（交上层 json.loads，归因清晰）。
    失败一律 LLMUnavailable（含 status/异常原文要点，不静默、不冒充成功）。
    """
    cfg = settings.ALIYUN_BAILIAN_CONFIG
    api_key = cfg.get("API_KEY")
    if not api_key:
        raise LLMUnavailable("未配置 ALIYUN_API_KEY，LLM 不可用（转规则降级）")
    model = model or settings.AGENT_CONFIG.get("FC_MODEL") or cfg["DEFAULT_MODEL"]
    tool_choice = tool_choice or settings.AGENT_CONFIG.get("FC_TOOL_CHOICE", "auto")
    mm_messages = [{"role": m.get("role"), "content": _to_mm_content(m.get("content"))}
                   for m in messages]
    t0 = time.perf_counter()   # M4-5：观测旁路计时（成功/失败路径同表）
    try:
        resp = dashscope.MultiModalConversation.call(
            api_key=api_key, model=model, messages=mm_messages,
            tools=list(tools), tool_choice=tool_choice, temperature=0)
    except Exception as e:
        record(source="agent.fc", model=model, ok=False,
               latency_ms=int((time.perf_counter() - t0) * 1000),
               error="调用异常 %s: %s" % (type(e).__name__, e))
        raise LLMUnavailable("LLM 调用异常 %s: %s" % (type(e).__name__, e)) from e
    status = _pick(resp, "status_code")
    if status not in (None, 200):
        record(source="agent.fc", model=model, ok=False, usage=extract_usage(resp),
               latency_ms=int((time.perf_counter() - t0) * 1000),
               error="status_code=%s code=%r message=%r" % (
                   status, _pick(resp, "code"), _pick(resp, "message")))
        raise LLMUnavailable("LLM 返回 status_code=%s code=%r message=%r" % (
            status, _pick(resp, "code"), _pick(resp, "message")))
    try:
        output = resp.output if isinstance(resp.output, dict) else {"choices": _pick(resp.output, "choices")}
        message = output["choices"][0]["message"]
    except (AttributeError, KeyError, IndexError, TypeError) as e:
        record(source="agent.fc", model=model, ok=False,
               latency_ms=int((time.perf_counter() - t0) * 1000),
               error="响应结构异常：%s" % e)
        raise LLMUnavailable("LLM 响应结构异常：%s" % e) from e
    raw_calls = _pick(message, "tool_calls") or []
    tool_calls = []
    for tc in raw_calls:
        fn = _pick(tc, "function")
        tool_calls.append({
            "name": _pick(fn, "name") or "",
            "arguments": _pick(fn, "arguments") or "{}",
        })
    latency = int((time.perf_counter() - t0) * 1000)   # M4-5：毫秒（perf_counter 差值）
    usage = extract_usage(resp)
    record(source="agent.fc", model=model, usage=usage, latency_ms=latency)
    return {"tool_calls": tool_calls,
            "content": _flatten_content(_pick(message, "content")),
            "usage": usage, "latency_ms": latency}
