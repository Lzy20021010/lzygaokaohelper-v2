# -*- coding: utf-8 -*-

"""M3-2 · RAG 检索工具（3 个 · 只读）：服务层直连，不经 rag.api 视图层。

对接面（M3 实施方案 §3.8）：
    from rag.services import get_search_service   —— 模块级单例
    from rag.retrieval import StructuredRetriever —— ids(criteria) 精确取全量 id 集合
criteria 仅用白名单 16 键（rag/retrieval/sql_recall.py 实测），禁止发明新键；
业务口径：region＝院校所在省（university.region）；target_region＝招生面向地区
（本组工具只暴露 region，两语义不混用）；candidate_type＝考生类别码。
空结果透传上游 degraded（不编造、不用空串/占位填充）；上游参数类错误
（RAGSearchError/StructuredError）统一转 ToolError：非法参数不执行、留上游原文。
"""

from django.conf import settings

from rag.retrieval import StructuredError, StructuredRetriever
from rag.services import RAGSearchError, get_search_service

from .base import MAX_TOP_K, ToolError, wrap_tool

_ANCHOR = "admission_data_id"   # 溯源锚点（rag.services 契约键，勿改名）

SCHEMA_SEARCH_COLLEGES = {
    "type": "object",
    "required": ["query"],
    "properties": {
        "query": {"type": "string", "minLength": 1},
        "region": {"type": "string", "description": "院校所在省（criteria.region，EQUAL）"},
        "exam_type": {"type": "string", "enum": ["GK", "VE"]},
        "year": {"type": "integer", "minimum": 1900, "maximum": 2100},
        "top_k": {"type": "integer", "minimum": 1, "maximum": MAX_TOP_K},
    },
}

SCHEMA_SEARCH_MAJORS = {
    "type": "object",
    "required": ["query"],
    "properties": {
        "query": {"type": "string", "minLength": 1},
        "major_name": {"type": "string", "description": "专业名（criteria.major_name，CONTAINS icontains）"},
        "major_category": {"type": "string", "description": "专业大类（criteria.major_category，EQUAL；归一化属 M3-3 两级路由，本步仅透传精确匹配）"},
        "exam_type": {"type": "string", "enum": ["GK", "VE"]},
        "year": {"type": "integer", "minimum": 1900, "maximum": 2100},
        "top_k": {"type": "integer", "minimum": 1, "maximum": MAX_TOP_K},
    },
}

SCHEMA_FILTER_BY_REGION = {
    "type": "object",
    "required": ["rows", "region"],
    "properties": {
        "rows": {"type": "array", "items": {"type": "object"}},
        "region": {"type": "string", "description": "院校所在省（按 university.region 精确集合过滤，非学校名字面含省名猜测）"},
        "exclude": {"type": "boolean", "description": "True＝反选（保留不在该省的行）"},
    },
}


def _default_top_k(top_k):
    """缺省取 settings.AGENT_CONFIG['TOOL_DEFAULT_TOP_K']；上限由工具层钳制 MAX_TOP_K。"""
    if top_k is None:
        top_k = settings.AGENT_CONFIG.get("TOOL_DEFAULT_TOP_K", MAX_TOP_K)
    return max(1, min(int(top_k), MAX_TOP_K))


def _run_search(query, criteria, top_k):
    """三路召回＋溯源＋text 组装的统一出口；payload 键只增不减原样透传。"""
    try:
        return get_search_service().search(
            query=query, criteria=criteria or None, top_k=_default_top_k(top_k),
            strategy=None, structured_mode="filter",
            include_raw=True, include_numeric=True)
    except RAGSearchError as e:
        raise ToolError("检索参数被上游服务拒绝：%s" % e) from e


@wrap_tool(SCHEMA_SEARCH_COLLEGES,
           "检索院校候选（含溯源）：可按院校所在省/考试类型/年份过滤；只读、无写库")
def search_colleges(query, region=None, exam_type=None, year=None, top_k=None):
    criteria = {}
    if region:
        criteria["region"] = region            # 院校所在省
    if exam_type:
        criteria["exam_type"] = exam_type
    if year:
        criteria["admission_year"] = int(year)
    return _run_search(query, criteria, top_k)


@wrap_tool(SCHEMA_SEARCH_MAJORS,
           "检索专业候选（含溯源）：专业名 CONTAINS／专业大类 EQUAL／考试类型／年份过滤；只读、无写库")
def search_majors(query, major_name=None, major_category=None, exam_type=None, year=None, top_k=None):
    criteria = {}
    if major_name:
        criteria["major_name"] = major_name
    if major_category:
        criteria["major_category"] = major_category
    if exam_type:
        criteria["exam_type"] = exam_type
    if year:
        criteria["admission_year"] = int(year)
    return _run_search(query, criteria, top_k)


@wrap_tool(SCHEMA_FILTER_BY_REGION,
           "按院校所在省过滤已有候选行：StructuredRetriever.ids 精确集合过滤（非名称猜测）；只读")
def filter_by_region(rows, region, exclude=False):
    try:
        id_set = set(StructuredRetriever().ids(criteria={"region": region}))
    except StructuredError as e:
        raise ToolError("criteria 校验失败：%s" % e) from e
    keep = []
    for i, row in enumerate(rows):
        if _ANCHOR not in row:
            raise ToolError("rows[%d] 缺少必填键 %s" % (i, _ANCHOR))
        try:
            aid = int(row[_ANCHOR])
        except (TypeError, ValueError):
            raise ToolError("rows[%d].%s=%r 不是整数" % (i, _ANCHOR, row[_ANCHOR]))
        if (aid in id_set) != bool(exclude):
            keep.append(row)
    return {"count": len(keep), "rows": keep, "region": region, "exclude": bool(exclude)}