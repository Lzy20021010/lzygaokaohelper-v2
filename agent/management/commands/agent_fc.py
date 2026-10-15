# -*- coding: utf-8 -*-

"""agent_fc（M3-3）：NL→工具参数映射 CLI 探针。

    python manage.py agent_fc --input "查一下福建的护理专业" [--student-id N] [--offline] [--json] [--execute]

退出码口径（§6.3）：0 成功；1 ToolError/ToolNotReadyError（映射非法/占位未就绪/执行失败，
stdout {"error": ...}）；2 未知工具/映射失败/参数组合错误/未预期异常（stderr 明确文案）。
--offline＝强制规则降级（零 LLM、确定性）；缺省有 key 走 LLM、无 key/LLM 失败自动降级。
🔴 只映射默认不执行；--execute 仅调只读工具，零写库。
"""

import json

from django.core.management.base import BaseCommand

from ...function_calling import FunctionCallError, map_tool_call, run_function_call
from ...tools import ToolError


class Command(BaseCommand):
    help = "M3-3 Function Calling 探针：自然语言 → 工具 + 参数（--offline 确定性规则路径）"

    def add_arguments(self, parser):
        parser.add_argument("--input", required=True, help="咨询师自然语言指令")
        parser.add_argument("--student-id", dest="student_id", type=int, default=None,
                            help="会话目标考生 id（供梯度/方案类工具填充）")
        parser.add_argument("--offline", action="store_true",
                            help="强制规则降级（零 LLM、确定性）")
        parser.add_argument("--execute", action="store_true",
                            help="映射后真实执行（只读工具）")
        parser.add_argument("--json", action="store_true", dest="as_json",
                            help="输出完整结果 JSON")

    def handle(self, *args, **options):
        use_llm = not options["offline"]
        try:
            result = run_function_call(
                options["input"], student_id=options["student_id"],
                execute=options["execute"], use_llm=use_llm)
        except ToolError as e:                     # 含 ToolNotReadyError
            self.stdout.write(json.dumps({"error": str(e)}, ensure_ascii=False, indent=2))
            raise SystemExit(1)
        except FunctionCallError as e:
            self.stderr.write("映射失败：%s" % e)
            raise SystemExit(2)
        except Exception as e:
            self.stderr.write("未预期异常 %s: %s" % (type(e).__name__, e))
            raise SystemExit(2)

        if options["as_json"]:
            self.stdout.write(json.dumps(result, ensure_ascii=False, indent=2, default=str))
            return
        mapping = result["mapping"]
        self.stdout.write("tool_name=%s | source=%s" % (mapping["tool_name"], mapping["source"]))
        self.stdout.write("tool_args=%s" % json.dumps(mapping["tool_args"], ensure_ascii=False))
        if result["executed"]:
            r = result["result"]
            if isinstance(r, dict):
                brief = {k: r[k] for k in ("count", "total", "degraded", "gradient",
                                           "method", "note", "region", "message") if k in r}
                self.stdout.write("executed=True 要点=%s" % json.dumps(brief, ensure_ascii=False, default=str))
            else:
                self.stdout.write("executed=True result=%s" % str(r)[:200])
        else:
            self.stdout.write("executed=False（仅映射；--execute 才执行）")