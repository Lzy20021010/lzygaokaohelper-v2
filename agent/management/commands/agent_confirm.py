# -*- coding: utf-8 -*-

"""agent_confirm（M3-6）：HITL 确认门 CLI 探针（跑图→展示待写入清单→approve/reject）。

    python manage.py agent_confirm --input "查福建的护理专业" --student-id 6 --dry-run --json
    ... --approve --confirmed-by N     （待确认→已确认，审计留痕）
    ... --reject [--reason TEXT]       （待确认→待生成，清 require_confirm）

退出码：0 正常（含未决策即返回 待确认）；1 HITLError/StateTransitionError（前置不满足/
二次确认等非法迁移）→ stdout {"error": ...}；2 参数错误（--approve/--reject 同给、
--approve 缺 --confirmed-by、状态名/JSON 错误）或图未预期异常。
🔴 零写库、零 LLM（--dry-run）、零检索——唯一写库动作（落 Plan）归 M3-9。
"""

import json

from django.core.management.base import BaseCommand

from ...graph import get_graph
from ...hitl import approve, build_pending_write, reject
from ...state import STATUS_PENDING_GENERATION
from ...statemachine import StateTransitionError
from ...hitl import HITLError


class Command(BaseCommand):
    help = "M3-6 HITL 确认门探针：待写入清单 + approve/reject（经状态机，不落库）"

    def add_arguments(self, parser):
        parser.add_argument("--input", required=True, help="咨询师自然语言指令")
        parser.add_argument("--student-id", dest="student_id", type=int, default=None)
        parser.add_argument("--dry-run", action="store_true", dest="dry_run",
                            help="零 LLM、零真实执行的确定性路径")
        parser.add_argument("--approve", action="store_true", help="确认（需 --confirmed-by）")
        parser.add_argument("--confirmed-by", dest="confirmed_by", type=int, default=None,
                            help="确认人＝咨询师 id")
        parser.add_argument("--reject", action="store_true", help="退回（待确认→待生成）")
        parser.add_argument("--reason", default="", help="退回原因（可选）")
        parser.add_argument("--json", action="store_true", dest="as_json")

    def handle(self, *args, **options):
        if options["approve"] and options["reject"]:
            self.stderr.write("--approve 与 --reject 互斥")
            raise SystemExit(2)
        if options["approve"] and options["confirmed_by"] is None:
            self.stderr.write("--approve 必须携带 --confirmed-by <咨询师id>")
            raise SystemExit(2)

        initial = {
            "user_input": options["input"],
            "status": STATUS_PENDING_GENERATION,
            "trace": [],
            "dry_run": bool(options["dry_run"]),
            "simulate_insufficient": False,
        }
        if options["student_id"] is not None:
            initial["student_id"] = options["student_id"]
        try:
            final = get_graph().invoke(initial)
        except Exception as e:
            self.stderr.write("图未预期异常 %s: %s" % (type(e).__name__, e))
            raise SystemExit(2)

        decision = "none"
        result_state = final
        try:
            if options["approve"]:
                decision = "approve"
                result_state = {**final, **approve(final, options["confirmed_by"])}
            elif options["reject"]:
                decision = "reject"
                result_state = {**final, **reject(final, options["reason"])}
        except (HITLError, StateTransitionError) as e:
            self.stdout.write(json.dumps({"error": str(e)}, ensure_ascii=False, indent=2))
            raise SystemExit(1)

        pw = result_state.get("pending_write") or build_pending_write(result_state)
        trace = result_state.get("trace") or []
        if options["as_json"]:
            payload = {
                "decision": decision,
                "status": result_state.get("status"),
                "require_confirm": result_state.get("require_confirm", False),
                "confirmed_by": result_state.get("confirmed_by"),
                "pending_write": pw,
                "trace_last": trace[-1] if trace else None,
            }
            self.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
        else:
            self.stdout.write("status=%s | require_confirm=%s | pending_write=%s" % (
                result_state.get("status"), result_state.get("require_confirm", False),
                json.dumps(pw, ensure_ascii=False, default=str)))
            if trace:
                self.stdout.write("trace 末条=[%s] %s | %s" % (
                    trace[-1].get("ts"), trace[-1].get("node"), trace[-1].get("summary")))