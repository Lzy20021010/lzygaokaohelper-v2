# -*- coding: utf-8 -*-
"""M4-5 · LLM 用量观测唯一收口模块（调用链追踪 + token 统计）。

落点裁定（M4-5 §〇）：
- 用量数据落 JSONL 文件（默认 `logs/llm_usage.jsonl`，`settings.LLM_USAGE_LOG_PATH` 可覆盖；
  相对路径以 BASE_DIR 为基准）——不建表、不做迁移（观测是运维态不是业务态）。
- 🔴 旁路红线（§〇-3）：record() 的记录失败**绝不可**影响业务返回——任何异常只留
  logger.warning，绝不向上抛。
- 本模块只允许 import 标准库 + django settings；🔴 禁 import dashscope
  （保持 agent/llm.py 的“唯一 dashscope 入口”事实；直调 SDK 的 QwenAnalyzer/
  ReportGenerator 把 response 传入 extract_usage 即可）。

每行字段（无值一律 null，不省略键，供 llm_stats 统一解析）：
    {"ts","source","model","ok","attempt","latency_ms",
     "input_tokens","output_tokens","total_tokens","error"}
响应给出的 total 与自算 input+output 不一致时：以响应为准并加 `total_from_response: true`。
"""

import json
import logging
import os
from datetime import datetime

from django.conf import settings

logger = logging.getLogger(__name__)

DEFAULT_PATH = "logs/llm_usage.jsonl"


def log_path():
    """用量日志绝对路径；settings.LLM_USAGE_LOG_PATH 可覆盖，相对路径以 BASE_DIR 为基准。"""
    p = getattr(settings, "LLM_USAGE_LOG_PATH", None) or DEFAULT_PATH
    if not os.path.isabs(p):
        p = os.path.join(str(settings.BASE_DIR), p)
    return p


def _pick(obj, key):
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


def _num(v):
    """数值化：int/float → int；bool/字符串/None/其他 → None（不估算、不抛异常）。"""
    if isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return int(v)
    return None


def extract_usage(resp):
    """从 dashscope 响应取用量 → {"input_tokens","output_tokens","total_tokens"}；取不到 → None。

    兼容三形态：resp.usage 为 dict / 为对象 / 完全缺失；键名兼容
    input_tokens|prompt_tokens、output_tokens|completion_tokens；
    total 缺失时 = input + output；三项全缺 → None。
    字段值非数字（None/""/字母）→ 该字段 None，不抛异常。
    """
    usage = _pick(resp, "usage")
    if usage is None:
        return None
    fin = _pick(usage, "input_tokens")
    if fin is None:
        fin = _pick(usage, "prompt_tokens")
    fout = _pick(usage, "output_tokens")
    if fout is None:
        fout = _pick(usage, "completion_tokens")
    ftot = _pick(usage, "total_tokens")
    inp, outp, tot = _num(fin), _num(fout), _num(ftot)
    if inp is None and outp is None and tot is None:
        return None
    if tot is None:
        tot = (inp or 0) + (outp or 0)
    return {"input_tokens": inp, "output_tokens": outp, "total_tokens": tot}


def record(*, source, model=None, usage=None, latency_ms=None,
           ok=True, attempt=1, error=None):
    """追加一行 JSON 到 log_path()；返回写入的 dict（便于调用方断言），失败返回 None。

    🔴 全程 try/except：磁盘/权限/序列化任何异常只 logger.warning，绝不冒泡到业务层。
    """
    usage = usage or {}
    inp = usage.get("input_tokens") if isinstance(usage, dict) else None
    outp = usage.get("output_tokens") if isinstance(usage, dict) else None
    tot = usage.get("total_tokens") if isinstance(usage, dict) else None
    line = {
        "ts": datetime.now().isoformat(timespec="seconds"),
        "source": source,
        "model": model,
        "ok": bool(ok),
        "attempt": attempt,
        "latency_ms": latency_ms,
        "input_tokens": inp,
        "output_tokens": outp,
        "total_tokens": tot,
        "error": error,
    }
    if tot is not None and inp is not None and outp is not None and (inp + outp) != tot:
        line["total_from_response"] = True   # 以响应 total 为准（§二-3）
    try:
        p = log_path()
        d = os.path.dirname(p)
        if d:
            os.makedirs(d, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(line, ensure_ascii=False) + "\n")
        return line
    except Exception as e:
        logger.warning("LLM usage 记录失败: %s", e)
        return None