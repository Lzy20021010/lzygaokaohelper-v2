# -*- coding: utf-8 -*-

"""M3-2 · 工具层公共底座（base）：异常 / 自研轻量 schema 校验 / 注册包装器。

- 零新依赖：自研 JSON-Schema 子集校验（required/type/enum/minimum/maximum/
  minLength/maxLength/items.type + 未知参数拒绝），非法参数一律 ToolError 且
  **不执行**（§七 硬约束 5，禁止静默空结果冒充成功）。
- 注册表条目形态（对齐 M3 实施方案 §3.6）：
      {"callable", "json_schema", "description", "side_effect", "ready"}
- ready=False 占位工具：wrap_tool 将条目 callable 换为桩——调用即抛
  ToolNotReadyError（message 必须点明依赖 M3-7 / M4-6；不编造、不半实现）。
- 工具级常量集中于此（如 MAX_TOP_K），不得散落硬编码。
"""

MAX_TOP_K = 50   # 检索 top_k 上限钳制（默认值＝settings.AGENT_CONFIG['TOOL_DEFAULT_TOP_K']）


class ToolError(RuntimeError):
    """工具调用失败（非法参数不执行）；消息须面向咨询师可读、含参数名。"""


class ToolNotReadyError(ToolError):
    """工具已注册但依赖未就绪（wps_kb_query→M3-7，export_report→M4-6）。"""


# JSON-Schema 子集：类型判定表（bool 不得当作 integer/number）
_TYPE_OK = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
}


def _got(v):
    return "bool" if isinstance(v, bool) else type(v).__name__


def validate_args(schema, args):
    """按 JSON-Schema 子集校验 args；通过→返回浅拷贝，失败→ToolError（不执行）。"""
    if not isinstance(args, dict):
        raise ToolError("工具参数必须为 JSON 对象（dict）")
    props = schema.get("properties") or {}
    for name in schema.get("required") or []:
        if name not in args:
            raise ToolError("缺少必填参数 %s" % name)
    unknown = sorted(set(args) - set(props))
    if unknown:
        raise ToolError("参数不在 schema 定义中：%s" % unknown)
    for name, spec in props.items():
        if name not in args:
            continue
        v = args[name]
        t = spec.get("type")
        if t == "integer" and isinstance(v, bool):
            raise ToolError("参数 %s 类型错误：期望 integer，收到 bool（不允许）" % name)
        if t in _TYPE_OK and not _TYPE_OK[t](v):
            raise ToolError("参数 %s 类型错误：期望 %s，收到 %s" % (name, t, _got(v)))
        if t == "string":
            if "minLength" in spec and len(v) < int(spec["minLength"]):
                raise ToolError("参数 %s 长度不足：minLength=%s，实际 %s" % (name, spec["minLength"], len(v)))
            if "maxLength" in spec and len(v) > int(spec["maxLength"]):
                raise ToolError("参数 %s 长度越界：maxLength=%s，实际 %s" % (name, spec["maxLength"], len(v)))
        if "enum" in spec and v not in spec["enum"]:
            raise ToolError("参数 %s=%r 不在枚举 %s" % (name, v, sorted(spec["enum"])))
        if t in ("integer", "number"):
            if "minimum" in spec and v < spec["minimum"]:
                raise ToolError("参数 %s=%s 低于下限 minimum=%s" % (name, v, spec["minimum"]))
            if "maximum" in spec and v > spec["maximum"]:
                raise ToolError("参数 %s=%s 超出上限 maximum=%s" % (name, v, spec["maximum"]))
        if t == "array":
            item_spec = spec.get("items") or {}
            it = item_spec.get("type")
            for i, item in enumerate(v):
                if it in _TYPE_OK and not _TYPE_OK[it](item):
                    raise ToolError("数组元素 %s[%d] 类型错误：期望 %s，收到 %s" % (name, i, it, _got(item)))
                if it == "object":
                    for r in item_spec.get("required") or []:
                        if r not in item:
                            raise ToolError("数组元素 %s[%d] 缺少必填键 %s" % (name, i, r))
    return dict(args)


def wrap_tool(schema, description, side_effect=False, ready=True, not_ready_message=None):
    """注册包装器（装饰器工厂）：产出注册表条目并挂到工具函数 `.tool_entry`。

    ready=False 时条目 callable 替换为占位桩：任何调用直接 ToolNotReadyError；
    schema/description 仍完整注册（供 M3-3 映射与 M3-7/M4-6 接线）。
    """
    def decorator(fn):
        if ready:
            entry_callable = fn
        else:
            def _not_ready(**_kwargs):
                raise ToolNotReadyError(not_ready_message or "%s 本期未就绪" % fn.__name__)
            entry_callable = _not_ready
        fn.tool_entry = {
            "callable": entry_callable,
            "json_schema": schema,
            "description": description,
            "side_effect": side_effect,
            "ready": ready,
        }
        return fn
    return decorator


def validate_and_call(tool_name, args, registry=None):
    """统一执行入口（CLI/后续图节点共用）：查注册表 → schema 校验 → 执行。

    未注册 → ToolError（CLI 层自行区分"未知工具"退出码）；非法 → ToolError 不执行。
    """
    if registry is None:
        from . import TOOL_REGISTRY
        registry = TOOL_REGISTRY
    entry = registry.get(tool_name)
    if entry is None:
        raise ToolError("未知工具 %s" % tool_name)
    validated = validate_args(entry["json_schema"], args)
    return entry["callable"](**validated)