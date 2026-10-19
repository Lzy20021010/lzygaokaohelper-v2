# -*- coding: utf-8 -*-

"""M3-3 · NL → 工具参数映射（Function Calling 主路径 + 确定性规则降级）。

结构（§6.2）：
    build_tool_specs   注册表 → 工具规格（json_schema 原样复用，**不改写**；恰 7 条）
    MajorRouter        两级路由（大类 EQUAL / 专业名 CONTAINS；口语类名归一，闭环 M2-7-OC-4）
    map_tool_call      LLM 主路径（agent.llm）或规则降级（source=fallback），
                       产出 args **一律经 validate_args 子集校验**（映射阶段宽松：必填可缺，
                       交由执行阶段 validate_and_call 严校验——对齐 §八 8/11 验收语义）
    run_function_call  映射 +（可选）真实执行；占位工具执行即 ToolNotReadyError（M3-7/M4-6）
    FunctionCallError  映射层错误（未注册工具 / 参数 JSON 非法 / 空输入）

🔴 本模块**不直接 import LLM SDK**（单一出口在 agent/llm.py）；零写库；
   LLM 不可用时**显式降级**（source='fallback'），绝不假装走了 LLM。
"""

import json
import logging
import re

from . import llm
from .llm import LLMUnavailable
from .tools import ToolError, validate_args

logger = logging.getLogger(__name__)

MAX_TOOL_SPECS = 7

MAJOR_CACHE_KEY = "agent:major_route:v1"
REGION_CACHE_KEY = "agent:region_list:v1"
_ROUTE_TTL = 86400   # 1 天

_EXPORT_WORDS = ("导出", "报告")
_QA_WORDS = ("政策", "经验", "怎么", "规定", "流程")
_GRADIENT_WORDS = ("梯度", "冲稳保", "定档", "冲还是稳", "是冲", "还是稳")
_FILL_WORDS = ("生成", "填报", "志愿", "方案")
_VE_WORDS = ("高职", "分类", "单招")
_GK_WORDS = ("物理", "普通", "高考")


class FunctionCallError(RuntimeError):
    """映射层错误（模型选择未注册工具 / arguments 非法 JSON / 空输入）。"""


def build_tool_specs(registry=None):
    """TOOL_REGISTRY → 工具规格列表：顺序与注册表严格一致；parameters 原样复用。"""
    if registry is None:
        from .tools import TOOL_REGISTRY
        registry = TOOL_REGISTRY
    specs = []
    for name, entry in registry.items():
        specs.append({
            "type": "function",
            "function": {
                "name": name,
                "description": entry["description"],
                "parameters": entry["json_schema"],   # 🔴 不改写（§七 硬约束 8）
            },
        })
    assert len(specs) == len(registry)
    return specs


class MajorRouter:
    """两级路由（类名归一）。数据源 core_data.MajorCatalog，只读。

    - term ∈ major_category（真实大类，19 值）        → ('major_category', term)  EQUAL
    - term ∈ sub_category（真实小类，如「计算机类」）→ ('major_category', 其大类) 归一化（不臆造：值为 MajorCatalog 真值）
    - 其余（含具体专业名如「护理」）                  → ('major_name', term)      CONTAINS（**不臆造大类**）
    """

    _data = None   # 进程内缓存（外加 Redis 一级）

    def _load(self):
        if MajorRouter._data is not None:
            return MajorRouter._data
        data = None
        try:
            from common.utils.CacheManager import CacheManager
            data = CacheManager.get(MAJOR_CACHE_KEY)
        except Exception:
            logger.debug("major 路由缓存读取失败，转直查", exc_info=True)
        if not isinstance(data, dict):
            from core_data.models import MajorCatalog
            rows = MajorCatalog.objects.exclude(major_category__isnull=True).values_list(
                "major_category", "sub_category", "major_name")
            categories, subs, name2cat, names = set(), set(), {}, set()
            for cat, sub, mname in rows:
                if not cat:
                    continue
                categories.add(cat)
                if sub:
                    subs.add(sub)
                    name2cat[sub] = cat
                if mname:
                    names.add(mname)
                    name2cat.setdefault(mname, cat)
            data = {"categories": sorted(categories), "subs": sorted(subs),
                    "names": sorted(names), "name2category": name2cat}
            try:
                from common.utils.CacheManager import CacheManager
                CacheManager.set(MAJOR_CACHE_KEY, data, timeout=_ROUTE_TTL)
            except Exception:
                logger.debug("major 路由缓存写入失败（忽略）", exc_info=True)
        MajorRouter._data = {
            "categories": set(data["categories"]),
            "subs": set(data["subs"]),
            "names": set(data["names"]),
            "name2category": dict(data["name2category"]),
        }
        return MajorRouter._data

    @property
    def categories(self):
        return self._load()["categories"]

    def route(self, term):
        t = (term or "").strip()
        if not t:
            return None
        data = self._load()
        if t in data["categories"]:
            return ("major_category", t)
        if t in data["subs"]:
            return ("major_category", data["name2category"][t])
        return ("major_name", t)

    def term_from_text(self, text):
        """词表最长匹配（确定性：按 (长度降序, 字典序) 取首个命中）。"""
        if not text:
            return None
        data = self._load()
        vocab = sorted(data["categories"] | data["subs"] | data["names"],
                       key=lambda v: (-len(v), v))
        for term in vocab:
            if term and term in text:
                return term
        return None


_regions_cache = None


def _regions():
    """省名白名单（University.region 真值集，只读 + Redis 缓存）。"""
    global _regions_cache
    if _regions_cache is not None:
        return _regions_cache
    data = None
    try:
        from common.utils.CacheManager import CacheManager
        data = CacheManager.get(REGION_CACHE_KEY)
    except Exception:
        logger.debug("region 缓存读取失败，转直查", exc_info=True)
    if not isinstance(data, list):
        from core_data.models import University
        data = sorted({r for r in University.objects.order_by().values_list(
            "region", flat=True).distinct() if r})
        try:
            from common.utils.CacheManager import CacheManager
            CacheManager.set(REGION_CACHE_KEY, data, timeout=_ROUTE_TTL)
        except Exception:
            logger.debug("region 缓存写入失败（忽略）", exc_info=True)
    _regions_cache = data
    return data


def _pick_region(text):
    for r in sorted(_regions(), key=lambda v: (-len(v), v)):
        if r in text:
            return r
    return None


def _pick_exam_type(text):
    if any(k in text for k in _VE_WORDS):
        return "VE"
    if any(k in text for k in _GK_WORDS):
        return "GK"
    return None


def _norm_format(text):
    low = (text or "").lower()
    if "pdf" in low:
        return "pdf"
    if "excel" in low or "表格" in (text or ""):
        return "excel"
    if "word" in low or "docx" in low:   # M4-6 三格式统一：规则侧同集合（docx 为输入别名→word，不是格式值）
        return "word"
    return None


def _schema_of(name):
    from .tools import TOOL_REGISTRY
    entry = TOOL_REGISTRY.get(name)
    if entry is None:
        raise FunctionCallError("未知工具 %s" % name)
    return entry


def _validate_partial(name, args):
    """映射阶段校验：类型/枚举/范围/未知键**一律严校验**；必填缺失暂放行（执行阶段严校验）。

    对齐 §八-8（映射 export_report 缺 plan_id 合法展示）与 §八-11（执行时报 M4-6）。
    非法值（枚举越界/类型错/未知键）→ ToolError（不执行）——§七 硬约束 5。
    """
    entry = _schema_of(name)
    schema = dict(entry["json_schema"])
    schema["required"] = []
    return validate_args(schema, args)


def _finish(name, args, source):
    validated = _validate_partial(name, args)
    return {"tool_name": name, "tool_args": validated, "source": source,
            "raw": {"content": None, "tool_calls": None}}


def _fallback_map(user_input, student_id=None):
    """确定性规则映射（零网络零随机；顺序＝§6.2.3 触发表：导出→政策→梯度→方案→专业→院校）。"""
    t = (user_input or "").strip()
    if not t:
        raise FunctionCallError("空输入，无法映射工具")
    router = MajorRouter()

    if any(k in t for k in _EXPORT_WORDS):
        args = {}
        fmt = _norm_format(t)
        if fmt:
            args["export_format"] = fmt
        m = re.search(r"(?:方案|plan)\s*#?\s*(\d{1,9})", t, re.IGNORECASE)
        if m:
            args["plan_id"] = int(m.group(1))
        return _finish("export_report", args, "fallback")

    if any(k in t for k in _QA_WORDS):
        return _finish("wps_kb_query", {"question": t}, "fallback")

    if any(k in t for k in _GRADIENT_WORDS) and student_id is not None:
        return _finish("calc_gradient", {"student_id": int(student_id)}, "fallback")

    if any(k in t for k in _FILL_WORDS) and student_id is not None:
        return _finish("batch_fill", {"student_id": int(student_id)}, "fallback")

    if ("专业" in t) or ("类" in t):
        args = {"query": t}
        term = router.term_from_text(t)
        if term:
            hit = router.route(term)
            if hit:
                args[hit[0]] = hit[1]
        exam = _pick_exam_type(t)
        if exam:
            args["exam_type"] = exam
        return _finish("search_majors", args, "fallback")

    args = {"query": t}
    region = _pick_region(t)
    if region:
        args["region"] = region
    exam = _pick_exam_type(t)
    if exam:
        args["exam_type"] = exam
    ym = re.search(r"(19|20)\d{2}", t)
    if ym:
        args["year"] = int(ym.group(0))
    return _finish("search_colleges", args, "fallback")


def _system_prompt(student_id):
    sid = ("本次会话考生 student_id=%s（可直接用于 calc_gradient/batch_fill）。" % student_id) if student_id is not None \
        else "本次未提供 student_id：需要考生参数的工具**不得杜撰** student_id。"
    return (
        "你是高招咨询工作台的工具调度器。规则（必须遵守）："
        "① 只能从给定 tools 中选择一个调用；"
        "② 参数只能使用各工具 schema 中列出的键与合法枚举值（exam_type 仅 GK/VE，年份为四位整数）；"
        "③ region 表示**院校所在省**（≠招生面向地区 target_region）；"
        "④ 不得编造用户未提供的信息（" + sid + "）；"
        "⑤ 意图不明确时选择最贴近的检索工具，而不是拒绝。"
    )


def _post_route(name, args):
    """LLM 产出的 major 类口语词做两级路由归一（大类/小类/专业名）。"""
    if name not in ("search_majors", "search_colleges"):
        return args
    router = MajorRouter()
    data = router._load()
    for key in ("major_category", "major_name"):
        v = (args.get(key) or "").strip()
        if not v:
            continue
        if key == "major_category" and v not in data["categories"]:
            hit = router.route(v)          # 小类/口语 → 真实大类；查不到则转专业名 CONTAINS
            args.pop(key)
            args[hit[0]] = hit[1]
        elif key == "major_name" and (v in data["categories"] or v in data["subs"]):
            hit = router.route(v)          # 类名词被误填专业名 → 归一
            args.pop(key)
            args[hit[0]] = hit[1]
    return args


def map_tool_call(user_input, *, student_id=None, use_llm=True):
    """NL → {tool_name, tool_args, source, raw}；只映射不执行。

    LLM 主路径失败（LLMUnavailable/无 tool_calls）→ **显式**规则降级 source='fallback'；
    FunctionCallError（未注册工具/非法 JSON/空输入）**向上抛**（不静默降级掩盖问题）。
    """
    if use_llm and llm.llm_available():
        try:
            messages = [
                {"role": "system", "content": _system_prompt(student_id)},
                {"role": "user", "content": user_input or ""},
            ]
            resp = llm.call_with_tools(messages, build_tool_specs())
            if not resp["tool_calls"]:
                raise LLMUnavailable("LLM 未返回 tool_calls（转规则降级）")
            first = resp["tool_calls"][0]
            name = first.get("name") or ""
            from .tools import TOOL_REGISTRY
            if name not in TOOL_REGISTRY:
                raise FunctionCallError("模型选择了未注册工具 %r" % name)
            try:
                args = json.loads(first.get("arguments") or "{}")
            except (TypeError, ValueError) as e:
                raise FunctionCallError("模型 arguments 非法 JSON：%s" % e)
            if not isinstance(args, dict):
                raise FunctionCallError("模型 arguments 非对象：%r" % (args,))
            args = _post_route(name, args)
            validated = _validate_partial(name, args)
            return {"tool_name": name, "tool_args": validated, "source": "llm",
                    "raw": {"content": resp.get("content"), "tool_calls": resp["tool_calls"]},
                    "usage": resp.get("usage"), "latency_ms": resp.get("latency_ms")}
        except LLMUnavailable as e:
            logger.info("LLM 主路径不可用，显式规则降级：%s", e)
    mapped = _fallback_map(user_input, student_id)
    mapped["raw"] = {"content": None, "tool_calls": None}
    mapped["usage"] = None       # M4-5：规则降级无 LLM 用量（调用方可无脑 mapped.get("usage")）
    mapped["latency_ms"] = None
    return mapped


def run_function_call(user_input, *, student_id=None, execute=False, use_llm=True):
    """映射 +（可选）执行。execute=True 时：占位工具直接 ToolNotReadyError（先于必填校验，
    对齐 §八-11）；真实工具走 validate_and_call 全量校验（非法不执行、异常向上抛）。"""
    mapped = map_tool_call(user_input, student_id=student_id, use_llm=use_llm)
    if not execute:
        return {"mapping": mapped, "executed": False}
    from .tools import TOOL_REGISTRY, validate_and_call
    entry = TOOL_REGISTRY[mapped["tool_name"]]
    if not entry["ready"]:
        entry["callable"](**mapped["tool_args"])   # 占位桩：必抛 ToolNotReadyError（M3-7/M4-6）
    result = validate_and_call(mapped["tool_name"], mapped["tool_args"])
    return {"mapping": mapped, "executed": True, "result": result}