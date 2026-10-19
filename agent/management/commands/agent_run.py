# -*- coding: utf-8 -*-

"""agent_run（M3-4）：全图探针 —— 离线 dry_run（确定性）/ 真机 一条命令跑通。

    python manage.py agent_run --input "<自然语言>" [--student-id N] [--dry-run]
                               [--simulate-insufficient] [--json] [--strict]

- --dry-run：零 LLM、零真实执行（intent 走规则映射、tool_exec 占位）——PM 确定性验收；
- --status/--confirmed-by：会话态种子（M4-6 CLI 探针；种子不经状态机，生产路径必须经 hitl.approve 逐级迁移）。
- --simulate-insufficient：dry_run 下置结果不足，驱动重规划分支（配合 trace 观察放宽）；
- --strict：终态 error 非空 → 退出码 1（默认图跑完即 0，工具错误落 tool_result 不抛）。
退出码：0 图跑完；1 --strict 且终态 error 非空；2 前置参数错误 / 图未预期异常。
🔴 零写库：真机路径仅调只读注册工具（batch_fill 候选不落库；HITL 写库归 M3-6）。
"""

import json

from django.core.management.base import BaseCommand

from ...graph import get_graph
from ...state import STATUS_PENDING_GENERATION


class Command(BaseCommand):
    help = "M3-4 全图探针：映射→规划→(首步)执行→组装→HITL 门（--dry-run 确定性离线）"

    def add_arguments(self, parser):
        parser.add_argument("--input", required=True, help="咨询师自然语言指令")
        parser.add_argument("--student-id", dest="student_id", type=int, default=None,
                            help="会话目标考生 id")
        parser.add_argument("--dry-run", action="store_true", dest="dry_run",
                            help="零 LLM、零真实执行的确定性路径")
        parser.add_argument("--simulate-insufficient", action="store_true", dest="simulate",
                            help="（仅 --dry-run）置结果不足，驱动重规划分支")
        parser.add_argument("--json", action="store_true", dest="as_json",
                            help="输出完整终态 JSON")
        parser.add_argument("--strict", action="store_true",
                            help="终态 error 非空时退出码 1")
        parser.add_argument("--status", choices=["待生成", "待确认", "已确认"], default="待生成",
                            help="会话态种子（仅 CLI 探针用；生产路径必须经 hitl.approve 逐级迁移）")
        parser.add_argument("--confirmed-by", dest="confirmed_by", type=int, default=None,
                            help="与 --status 已确认 同用，写入会话态 confirmed_by（审计留痕用）")

    def handle(self, *args, **options):
        if options["simulate"] and not options["dry_run"]:
            self.stderr.write("--simulate-insufficient 仅可与 --dry-run 同用")
            raise SystemExit(2)
        if options["status"] == "已确认" and options["confirmed_by"] is None:
            self.stderr.write("--status 已确认 必须同时提供 --confirmed-by（审计留痕）")
            raise SystemExit(2)
        # M4-6：--status 种子不经状态机（会话态初值，不是迁移）；缺省 待生成 与 HEAD 行为一致
        initial = {
            "user_input": options["input"],
            "status": options["status"],
            "trace": [],
            "dry_run": bool(options["dry_run"]),
            "simulate_insufficient": bool(options["simulate"]),
        }
        if options["confirmed_by"] is not None:
            initial["confirmed_by"] = options["confirmed_by"]
        if options["student_id"] is not None:
            initial["student_id"] = options["student_id"]
        try:
            final = get_graph().invoke(initial)
        except Exception as e:
            self.stderr.write("图未预期异常 %s: %s" % (type(e).__name__, e))
            raise SystemExit(2)

        if options["as_json"]:
            self.stdout.write(json.dumps(final, ensure_ascii=False, indent=2, default=str))
        else:
            trace = final.get("trace") or []
            self.stdout.write("== 节点轨迹 trace（%d 条）==" % len(trace))
            for i, e in enumerate(trace, start=1):
                self.stdout.write("  %d. [%s] %s | %s" % (i, e.get("ts"), e.get("node"), e.get("summary")))
            steps = final.get("plan_steps") or []
            tr = final.get("tool_result") or {}
            self.stdout.write("intent=%s｜步骤数=%d｜首步=%s｜sufficient=%s｜candidates=%d｜status=%s｜error=%s" % (
                final.get("intent"), len(steps),
                (steps[0].get("tool") if steps else "无"),
                tr.get("sufficient"), len(final.get("candidates") or []),
                final.get("status"), final.get("error")))
            if final.get("answer"):
                self.stdout.write("answer=%s" % final["answer"])
            # M4-5：用量摘要行（数据取会话 usage 通道；非 LLM 路径明示未调用）
            usage = final.get("usage") or []
            if usage:
                def _sum(key):
                    vals = [x.get(key) for x in usage
                            if isinstance(x, dict) and x.get(key) is not None]
                    return sum(vals) if vals else None
                inp, outp, tot, lat = (_sum("input_tokens"), _sum("output_tokens"),
                                       _sum("total_tokens"), _sum("latency_ms"))
                fmt = lambda v: "—" if v is None else str(v)
                self.stdout.write("LLM 用量：calls=%d｜input=%s｜output=%s｜total=%s｜耗时=%s" % (
                    len(usage), fmt(inp), fmt(outp), fmt(tot),
                    ("%dms" % lat) if lat is not None else "—"))
            else:
                self.stdout.write("LLM 用量：无（本路径未调用 LLM）")
        if options["strict"] and final.get("error"):
            raise SystemExit(1)