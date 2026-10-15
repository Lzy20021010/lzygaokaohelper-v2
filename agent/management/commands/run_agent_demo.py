# -*- coding: utf-8 -*-

"""run_agent_demo（M3-9）：核心演示场景 CLI —— 一句话跑通全链。

    python manage.py run_agent_demo --input "<NL>" [--student-id N] [--consultant-id N]
           [--dry-run] [--approve | --reject [--reason TEXT]] [--json]

链路：跑图（映射→规划→多步执行→组装→HITL 门）→ 人工决策 →（仅 approve 后）唯一落库。
🔴 HITL 铁律：不提供自动确认——不给 --approve/--reject 即停在 待确认、**不落库**；
--approve 必须带 --consultant-id（确认人真实）。
退出码：0 正常（含停在 待确认）；1 业务拒绝（HITLError/StateTransitionError/ScenarioError）
→ stdout {"error": …}；2 参数错误 / 图未预期异常。
"""

import json

from django.core.management.base import BaseCommand

from ...hitl import HITLError
from ...scenario import ScenarioError, run_demo
from ...statemachine import StateTransitionError


class Command(BaseCommand):
    help = "M3-9 核心演示场景（多步执行 + 确认后唯一落库）"

    def add_arguments(self, parser):
        parser.add_argument("--input", required=True, help="咨询师一句话指令")
        parser.add_argument("--student-id", dest="student_id", type=int, default=None)
        parser.add_argument("--consultant-id", dest="consultant_id", type=int, default=None,
                            help="确认人（--approve 必填）")
        parser.add_argument("--dry-run", action="store_true", dest="dry_run",
                            help="零 LLM、零真实执行的确定性路径")
        parser.add_argument("--approve", action="store_true", help="人工确认并落库")
        parser.add_argument("--reject", action="store_true", help="退回（待确认→待生成，不写库）")
        parser.add_argument("--reason", default=None, help="退回原因")
        parser.add_argument("--json", action="store_true", dest="as_json")

    def handle(self, *args, **options):
        if options["approve"] and options["reject"]:
            self.stderr.write("--approve 与 --reject 互斥")
            raise SystemExit(2)
        if options["approve"] and options["consultant_id"] is None:
            self.stderr.write("--approve 必须携带 --consultant-id <咨询师id>（HITL 铁律）")
            raise SystemExit(2)
        try:
            result = run_demo(
                options["input"],
                student_id=options["student_id"],
                consultant_id=options["consultant_id"],
                approve=bool(options["approve"]),
                reject_reason=options["reason"] if options["reject"] else None,
                dry_run=bool(options["dry_run"]))
        except (HITLError, StateTransitionError, ScenarioError) as e:
            self.stdout.write(json.dumps({"error": str(e)}, ensure_ascii=False, indent=2))
            raise SystemExit(1)
        except Exception as e:
            self.stderr.write("未预期异常 %s: %s" % (type(e).__name__, e))
            raise SystemExit(2)

        final = result["final"]
        trace = final.get("trace") or []
        if options["as_json"]:
            payload = {"decision": result["decision"],
                       "status": final.get("status"),
                       "pending_write": final.get("pending_write"),
                       "plan": result["plan"],
                       "trace_last": trace[-1] if trace else None}
            self.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
            return
        self.stdout.write("== 节点轨迹 trace（%d 条）==" % len(trace))
        for i, t in enumerate(trace, start=1):
            self.stdout.write("  %d. [%s] %s | %s" % (i, t.get("ts"), t.get("node"), t.get("summary")))
        self.stdout.write("decision=%s｜status=%s｜步骤数=%d｜候选数=%d｜plan=%s" % (
            result["decision"], final.get("status"), len(final.get("plan_steps") or []),
            len(final.get("candidates") or []),
            json.dumps(result["plan"], ensure_ascii=False) if result["plan"] else "未落库"))