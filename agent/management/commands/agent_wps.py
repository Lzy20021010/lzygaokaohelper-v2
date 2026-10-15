# -*- coding: utf-8 -*-

"""agent_wps（M3-7）：WPS 知识库问答 CLI 探针（直接调注册工具，不经图）。

    python manage.py agent_wps --question "<问题>" [--kuid <kuid>] [--top-n N] [--json]

参数经 TOOL_REGISTRY schema 校验（空问题 minLength=1 → 不执行）。
退出码：0 成功（含 degraded=True 显式降级）；1 ToolError（非法 kuid/未登录拒绝/非 200/
CLI 缺失/超时等）→ stdout {"error": …}；2 未预期异常 → stderr。
🔴 只读外部知识库：零写库、零 LLM。
"""

import json

from django.core.management.base import BaseCommand

from ...tools import ToolError, validate_and_call


class Command(BaseCommand):
    help = "M3-7 WPS 知识库问答探针（kwiki-cli 只读封装，不经编排图）"

    def add_arguments(self, parser):
        parser.add_argument("--question", required=True, help="政策/流程类问题")
        parser.add_argument("--kuid", default=None, help="知识库 kuid（缺省＝AGENT_CONFIG.WPS_DEFAULT_KUID）")
        parser.add_argument("--top-n", dest="top_n", type=int, default=None, help="溯源条数上限 1..10")
        parser.add_argument("--json", action="store_true", dest="as_json")

    def handle(self, *args, **options):
        tool_args = {"question": options["question"]}
        if options["kuid"]:
            tool_args["kuid"] = options["kuid"]
        if options["top_n"] is not None:
            tool_args["top_n"] = options["top_n"]
        try:
            result = validate_and_call("wps_kb_query", tool_args)
        except ToolError as e:
            self.stdout.write(json.dumps({"error": str(e)}, ensure_ascii=False, indent=2))
            raise SystemExit(1)
        except Exception as e:
            self.stderr.write("未预期异常 %s: %s" % (type(e).__name__, e))
            raise SystemExit(2)

        if options["as_json"]:
            self.stdout.write(json.dumps(result, ensure_ascii=False, indent=2, default=str))
            return
        self.stdout.write("degraded=%s kuid=%s" % (result.get("degraded"), result.get("kuid")))
        text = (result.get("text") or "")[:200]
        self.stdout.write("text=%s" % (text or "(空)"))
        srcs = result.get("reply_sources") or []
        self.stdout.write("reply_sources=%d 条" % len(srcs))
        if srcs:
            first = srcs[0]
            self.stdout.write("首条: fname=%r link_url=%r" % (first.get("fname"), first.get("link_url")))