# -*- coding: utf-8 -*-

"""M3-2 · WPS 知识库问答工具（1 个 · 依赖占位）。

wps_kb_query 依赖 **M3-7**（kwiki-cli 知识库对接）：本步不接 kwiki-cli、
不得调用任何检索/问答通道、不得编造答案——仅注册契约（schema/description
完整，供 M3-3 映射与 M3-7 接线），调用即 ToolNotReadyError（显式未就绪）。
默认库 kuid 约定＝settings.AGENT_CONFIG['WPS_DEFAULT_KUID']（M3-1 已配，
本步不读取使用，属 M3-7 职责）。
"""

from .base import ToolError, ToolNotReadyError, wrap_tool

SCHEMA_WPS_KB_QUERY = {
    "type": "object",
    "required": ["question"],
    "properties": {
        "question": {"type": "string", "minLength": 1, "description": "政策/流程类自然语言问题"},
        "kuid": {"type": "string",
                 "description": "知识库 kuid；缺省取 settings.AGENT_CONFIG['WPS_DEFAULT_KUID']（M3-7 生效）"},
        "top_n": {"type": "integer", "minimum": 1, "maximum": 10, "description": "返回知识条目数"},
    },
}


@wrap_tool(SCHEMA_WPS_KB_QUERY,
           "WPS 知识库政策/流程问答。依赖 M3-7（kwiki-cli 知识库对接），本步仅注册契约、显式未就绪",
           ready=False,
           not_ready_message="wps_kb_query 依赖 M3-7（kwiki-cli 知识库对接），本期未就绪")
def wps_kb_query(question, kuid=None, top_n=None):
    raise ToolNotReadyError("wps_kb_query 依赖 M3-7（kwiki-cli 知识库对接），本期未就绪")