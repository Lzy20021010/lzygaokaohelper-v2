# -*- coding: utf-8 -*-

"""agent_tools（M3-2）：工具注册表 CLI 探针 —— --list / --probe <tool> --args '<json>'。

    python manage.py agent_tools --list
    python manage.py agent_tools --probe search_colleges --args '{"query":"福建 护理","top_k":3}'

退出码口径（§6.5）：
    0  成功：stdout 输出业务结果 JSON（ensure_ascii=False, indent=2, default=str；
       admission_data_id 等整数键保持 int）；
    1  ToolError / ToolNotReadyError（非法参数不执行、占位依赖未就绪）：
       stdout 输出 {"error": "<message>"}；
    2  未知工具 / --args 非法 JSON / 参数组合错误 / 未预期异常：stderr 明确文案。
🔴 只读：本命令不触碰任何业务表写入路径，不调用任何大模型（Function Calling 属 M3-3）。
"""

import json

from django.core.management.base import BaseCommand

from ...tools import TOOL_REGISTRY, ToolError, validate_and_call


class Command(BaseCommand):
    help = "M3-2 工具注册表：--list 列出全部工具；--probe <tool> --args '<json>' 单工具直调探针"

    def add_arguments(self, parser):
        parser.add_argument("--list", action="store_true", dest="tool_list",
                            help="列出注册工具（name | side_effect | ready | description）")
        parser.add_argument("--probe", metavar="TOOL", help="直调的工具名（须已注册）")
        parser.add_argument("--args", dest="tool_args", default="{}",
                            help="工具参数（JSON 对象字符串，缺省 {}）")

    def handle(self, *args, **options):
        if options["tool_list"] and options["probe"]:
            self.stderr.write("--list 与 --probe 二选一")
            raise SystemExit(2)
        if options["tool_list"]:
            for name, entry in TOOL_REGISTRY.items():
                self.stdout.write("%s | side_effect=%s | ready=%s | %s" % (
                    name, entry["side_effect"], entry["ready"], entry["description"]))
            return
        if not options["probe"]:
            self.stderr.write("请提供 --list 或 --probe <tool> 其一")
            raise SystemExit(2)

        tool_name = options["probe"]
        raw = (options["tool_args"] or "{}").strip() or "{}"
        try:
            parsed = json.loads(raw)
        except (TypeError, ValueError) as e:
            self.stderr.write("--args 不是合法 JSON（未执行）：%s" % e)
            raise SystemExit(2)
        if tool_name not in TOOL_REGISTRY:
            self.stderr.write("未知工具 %s（--list 可查看已注册工具）" % tool_name)
            raise SystemExit(2)
        try:
            result = validate_and_call(tool_name, parsed)
        except ToolError as e:                 # 含 ToolNotReadyError：非法参数/依赖未就绪
            self.stdout.write(json.dumps({"error": str(e)}, ensure_ascii=False, indent=2))
            raise SystemExit(1)
        except Exception as e:                 # 未预期异常：显式类型+消息，绝不静默
            self.stderr.write("未预期异常 %s: %s" % (type(e).__name__, e))
            raise SystemExit(2)
        self.stdout.write(json.dumps(result, ensure_ascii=False, indent=2, default=str))