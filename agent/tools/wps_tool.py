# -*- coding: utf-8 -*-

"""M3-2 契约注册 → M3-7 转真实 · WPS 知识库问答工具（只读）。

对接面：外部 Node CLI `kwiki-cli` 的只读子命令 `kwiki knowledge-view-ask`
（--format json 由 CLI 聚合为单个 JSON，本层不解析 SSE 流；仅 ask 路径，
file-list/上传/删除等一律不做——范围说明 §一）。
归一：`answer_citations[0].text → text`；`answer_citations[0].reply_sources[] →
reply_sources[]`（键仅取 fname/link_url/folder_id/fileid/pages，**缺项不填充、不臆造**）。

跨平台可移植（§五·之二 v1.2）：
- CLI 定位：`WPS_KWIKI_CLI` 环境变量优先，否则 `shutil.which("kwiki-cli")`；不硬编码路径；
- Windows 形态：解析结果以 .cmd/.bat 结尾 → argv 前缀 `cmd.exe /c <path>`；argv 一律**列表**
  传参（无 shell 继承），杜绝注入；
- 凭据：`X_KWIKI_AUTH`、`KWIKI_BASE_URL` 等由环境透传（env=os.environ.copy()，子进程继承）；
  代码内不做 device-flow 登录、不读写 OS keyring、token 不入代码/不入 settings；
- 运行时前提 Node.js≥18；`timeout` 必备；encoding='utf-8'。

错误/降级（不编造）：CLI 缺失/非零退出/输出非 JSON/code≠100200/超时 → ToolError 明确文案；
code=100200 但空答案 → degraded=True 显式降级。默认库 kuid＝
settings.AGENT_CONFIG['WPS_DEFAULT_KUID']（BC-4：全项目统一沿用同一知识库）。
🔴 只读：零写库、无任何业务表写入；不缓存（缓存属 M4）。
"""

import json
import logging
import os
import shutil
import subprocess

from django.conf import settings

from .base import ToolError, wrap_tool

logger = logging.getLogger(__name__)

WPS_ASK_TIMEOUT = 60      # 单次问答超时（秒）——§七 硬约束 10
WPS_DEFAULT_TOP_N = 5     # reply_sources 缺省截断条数
WPS_OK_CODE = 100200      # kwiki 成功码（PM 实机取证契约）

# 🔴 schema 与 M3-2 注册时逐字一致（契约只增不减，§七-5）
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

_SOURCE_KEYS = ("fname", "link_url", "folder_id", "fileid", "pages")

_INSTALL_HINT = ("kwiki-cli 不可用：需安装 Node.js（≥18）并全局安装 kwiki-cli"
                 "（或设环境变量 WPS_KWIKI_CLI 指向可执行文件），且其位于 PATH")


def _resolve_cli():
    """返回 argv 前缀：.cmd/.bat（Windows 形态）→ cmd.exe /c 包装；否则直接路径。"""
    cli = (os.environ.get("WPS_KWIKI_CLI") or "").strip() or shutil.which("kwiki-cli")
    if not cli:
        raise ToolError(_INSTALL_HINT)
    if os.environ.get("WPS_KWIKI_CLI") and not os.path.exists(cli):
        raise ToolError("%s（WPS_KWIKI_CLI 指向的路径不存在：%s）" % (_INSTALL_HINT, cli))
    if os.path.splitext(cli)[1].lower() in (".cmd", ".bat"):
        return ["cmd.exe", "/c", cli]
    return [cli]


def _run_ask(kuid, question):
    """kwiki knowledge-view-ask（--format json）→ 解析后的顶层 payload（dict）。"""
    argv = _resolve_cli() + ["kwiki", "knowledge-view-ask",
                             "--kuid", kuid, "--input", question, "--format", "json"]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, encoding="utf-8",
                              timeout=WPS_ASK_TIMEOUT, check=False, env=os.environ.copy())
    except FileNotFoundError as e:
        raise ToolError("%s（无法启动：%s）" % (_INSTALL_HINT, e))
    except OSError as e:
        raise ToolError("kwiki-cli 启动失败（%s: %s）" % (type(e).__name__, e))
    except subprocess.TimeoutExpired:
        raise ToolError("WPS 知识库问答超时（%ds）" % WPS_ASK_TIMEOUT)
    if proc.returncode != 0:
        raise ToolError("kwiki-cli 退出码=%s：%s" % (
            proc.returncode, (proc.stderr or "").strip()[:200]))
    try:
        payload = json.loads(proc.stdout or "")
    except (TypeError, ValueError) as e:
        raise ToolError("kwiki-cli 输出非合法 JSON：%s（stdout 前 200 字=%r）" % (e, (proc.stdout or "")[:200]))
    if not isinstance(payload, dict):
        raise ToolError("kwiki-cli 输出非 JSON 对象（收到 %s）" % type(payload).__name__)
    return payload


def _norm_sources(reply_sources, top_n):
    """溯源条目归一：仅取契约键（缺项不填充不臆造），截断到 top_n。"""
    out = []
    for s in reply_sources or []:
        if not isinstance(s, dict):
            continue
        out.append({k: s[k] for k in _SOURCE_KEYS if k in s})
    return out[:max(1, int(top_n))]


@wrap_tool(SCHEMA_WPS_KB_QUERY,
           "WPS 知识库政策/流程问答：调 kwiki-cli 知识库智能问答（只读），返回 {text, reply_sources[]} "
           "带溯源链接（fname+link_url）；kuid 缺省取 AGENT_CONFIG['WPS_DEFAULT_KUID']；"
           "空答案显式降级不编造")
def wps_kb_query(question, kuid=None, top_n=None):
    kuid = (kuid or settings.AGENT_CONFIG.get("WPS_DEFAULT_KUID") or "").strip()
    if not kuid:
        raise ToolError("未提供 kuid 且未配置 WPS_DEFAULT_KUID")
    payload = _run_ask(kuid, question)
    code = payload.get("code")
    if code != WPS_OK_CODE:
        msg = payload.get("message") or payload.get("msg") or payload.get("caution") or ""
        raise ToolError("WPS 知识库返回 code=%s message=%r（未编造）" % (code, msg))
    ac = (payload.get("answer_citations") or [{}])[0]
    if not isinstance(ac, dict):
        ac = {}
    text = (ac.get("text") or "").strip()
    sources = _norm_sources(ac.get("reply_sources") or [], top_n or WPS_DEFAULT_TOP_N)
    if text == "" and sources == []:
        return {"text": "", "reply_sources": [], "kuid": kuid, "question": question,
                "degraded": True, "message": "知识库未返回可用答案（系统不编造）"}
    return {"text": text, "reply_sources": sources, "kuid": kuid, "question": question,
            "degraded": False, "caution": payload.get("caution")}