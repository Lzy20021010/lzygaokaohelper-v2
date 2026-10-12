# -*- coding: utf-8 -*-
"""agent_smoke（M3-1）：骨架冒烟——编译并运行最小状态图。

    python manage.py agent_smoke --input "任意中文指令" [--insufficient] [--json]

🔴 零 LLM 调用、零业务检索、零写库（不触碰任何业务表）。
"""
import json

from django.core.management.base import BaseCommand

from ...graph import get_graph
from ...state import STATUS_PENDING_GENERATION


class Command(BaseCommand):
    help = "M3-1 LangGraph 编排骨架冒烟（节点轨迹 + 条件边分支验证）"

    def add_arguments(self, parser):
        parser.add_argument("--input", required=True, help="模拟咨询师自然语言指令")
        parser.add_argument("--insufficient", action="store_true",
                            help="置 simulate_insufficient=True，触发 planner 重规划分支")
        parser.add_argument("--json", action="store_true", dest="as_json",
                            help="输出完整最终状态 JSON（供 PM 独立取证）")

    def handle(self, *args, **options):
        initial = {
            "user_input": options["input"],
            "status": STATUS_PENDING_GENERATION,
            "trace": [],
        }
        if options["insufficient"]:
            initial["simulate_insufficient"] = True

        final = get_graph().invoke(initial)

        if options["as_json"]:
            self.stdout.write(json.dumps(final, ensure_ascii=False, indent=2, default=str))
            return

        self.stdout.write("== 节点轨迹 trace（%d 条）==" % len(final.get("trace", [])))
        for i, e in enumerate(final.get("trace", []), start=1):
            self.stdout.write("  %d. [%s] %s | %s" % (i, e.get("ts"), e.get("node"), e.get("summary")))
        self.stdout.write("== 最终状态 ==")
        self.stdout.write("  intent          = %s" % final.get("intent"))
        self.stdout.write("  status          = %s" % final.get("status"))
        self.stdout.write("  require_confirm = %s" % final.get("require_confirm"))
        self.stdout.write("  candidates 条数 = %d" % len(final.get("candidates") or []))
        self.stdout.write("  error           = %s" % final.get("error"))
