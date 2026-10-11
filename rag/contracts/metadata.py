# -*- coding: utf-8 -*-
"""
RAG metadata 契约（代码化唯一真相来源）
契约标识：RAG-META-CONTRACT-20261009-v1（已冻结）
正本：F:/计算机综合文档/.../04_数据资产/01_数据源盘点与契约/RAG检索契约_metadata_M2-3_20261009_v1.md

【业务口径（防后人误判，来自 PM 计划 2026-10-09 §三，必须遵守）】
1. project_name 是【招生项目名称】，不是招生院校名称！一所院校可同时设立多个招生项目，
   以【后缀】区分（如"（定向专业）""（定向专业，高本贯通）"），与高招计划、志愿填报系统口径统一。
   → 实测 97.0% 记录中 project_name 恰等于 university_name，这是【正常业务表现】，
     【不得】视为文本重复、模板缺陷或待优化项。
2. admission_rank / admission_rank_num 在 exam_type=="VE" 上恒为空是【业务前提 BC-1】：
   福建高职分类考试官方不提供一分一段表（市面表格为机构收集的非官方数据）。
   → 不得计入数据质量问题，不得提示"数据缺口/需补录"（V12 静默）。
3. tuition_fee 为字符串且含"免费""公费"等【合法业务文本】，不可强转数值；
   转换失败即 tuition_fee_num=null，原文永远保留在 tuition_fee。
4. admission_major_code 是【招生】专业代码（GK 3 位 / VE 2 位），
   ≠ MajorCatalog.major_code（专业目录 6 位，可带 T/K 后缀）。
5. 数值纪律：*_num 转换失败一律为 None，【严禁】以 0、均值、插值或任何推断值填充。

【缺失判定纪律】字符串缺失现状有两种表示（空串 "" 与 null），以本模块 is_missing() 统一收口
（技术债 TD-1：不重跑语料）。任何消费方禁止用 `if v:` 或 `== ""` 单条件判断缺失。
"""
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

CONTRACT_VERSION = "RAG-META-CONTRACT-20261009-v1"

TOP_LEVEL_KEYS = ("admission_data_id", "text", "metadata")
IDEMPOTENT_KEY = "admission_data_id"
VECTOR_TEXT_KEY = "text"
EXAM_TYPE_ENUM = ("GK", "VE")

# metadata 25 键（按契约正本 §三顺序；角色见 KEY_ROLES）
METADATA_KEYS = (
    # key（标识/回查主键）
    "admission_data_id", "admission_major_id", "university_id",
    # filter（结构化筛选）
    "admission_year", "exam_type", "candidate_type", "target_region", "admission_major_code",
    # raw（数值原文留存）
    "planned_enrollment", "highest_score", "lowest_score", "average_score", "admission_rank", "tuition_fee",
    # numeric（数值取数）
    "planned_enrollment_num", "highest_score_num", "lowest_score_num", "average_score_num",
    "admission_rank_num", "tuition_fee_num",
    # display（展示与溯源）
    "university_name", "major_name", "major_direction", "candidate_type_display", "project_name",
)

KEY_ROLES = {
    "key": ("admission_data_id", "admission_major_id", "university_id"),
    "filter": ("admission_year", "exam_type", "candidate_type", "target_region", "admission_major_code"),
    "raw": ("planned_enrollment", "highest_score", "lowest_score", "average_score", "admission_rank", "tuition_fee"),
    "numeric": ("planned_enrollment_num", "highest_score_num", "lowest_score_num", "average_score_num",
                "admission_rank_num", "tuition_fee_num"),
    "display": ("university_name", "major_name", "major_direction", "candidate_type_display", "project_name"),
}

# 必需非缺失 14 键（is_missing 判定，缺失即 error）
REQUIRED_NON_EMPTY = (
    "admission_data_id", "admission_major_id", "university_id", "admission_year", "exam_type",
    "candidate_type", "admission_major_code", "planned_enrollment", "tuition_fee",
    "planned_enrollment_num", "university_name", "major_name", "candidate_type_display", "project_name",
)

# 允许缺失 11 键
NULLABLE_KEYS = (
    "target_region", "highest_score", "lowest_score", "average_score", "admission_rank", "major_direction",
    "highest_score_num", "lowest_score_num", "average_score_num", "admission_rank_num", "tuition_fee_num",
)

# 类型声明：int / int|None / float|None / str（校验时 bool 必须从 int 中显式排除）
TYPE_INT = ("admission_data_id", "admission_major_id", "university_id", "admission_year", "planned_enrollment_num")
TYPE_INT_OR_NONE = ("admission_rank_num",)
TYPE_FLOAT_OR_NONE = ("highest_score_num", "lowest_score_num", "average_score_num", "tuition_fee_num")
TYPE_STR = tuple(k for k in METADATA_KEYS
                 if k not in TYPE_INT + TYPE_INT_OR_NONE + TYPE_FLOAT_OR_NONE)

# BC-1 业务约束常量
RANK_KEYS = ("admission_rank", "admission_rank_num")
RANK_EXPECTED_NON_EMPTY_EXAM_TYPES = ("GK",)   # VE 不期望有位次（BC-1 静默）

# M2-9 引用溯源最小集
CITATION_FIELDS = ("admission_data_id", "university_name", "major_name",
                   "admission_year", "exam_type", "candidate_type_display")


# 数值口径真相源＝本模块；build_rag_corpus 与 M2-9 溯源共用（勿另立）。
RE_NONNUM = re.compile(r'[^\d.]')

def to_num(raw, integer=False):
    # 字符串 -> 数值（失败 None，绝不编造）；原件另存，数值仅供取数
    if raw is None:
        return None
    s = RE_NONNUM.sub('', str(raw))
    if not s or s == '.':
        return None
    try:
        f = float(s)
    except ValueError:
        return None
    if integer and f.is_integer():
        return int(f)
    return round(f, 2)

def is_missing(v: Any) -> bool:
    """契约规定的缺失判定：None 或 空白字符串 均视为缺失。所有消费方统一使用本函数。"""
    return v is None or (isinstance(v, str) and v.strip() == "")


@dataclass
class Issue:
    rule: str                 # "V1".."V13"
    level: str                # "error" | "warning"
    key: Optional[str]        # 关联键（可空）
    message: str
    line_no: Optional[int] = None


def _is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def _is_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _type_ok(key: str, v: Any) -> bool:
    if key in TYPE_INT:
        return _is_int(v)
    if key in TYPE_INT_OR_NONE:
        return v is None or _is_int(v)
    if key in TYPE_FLOAT_OR_NONE:
        # JSON 数字 699 与 699.0 表达同一数值，int/float 均视为合法数字表示
        return v is None or _is_number(v)
    if key in TYPE_STR:
        return v is None or isinstance(v, str) if key in NULLABLE_KEYS else isinstance(v, str)
    return True


def _num_consistent(num: Any, raw: Any) -> bool:
    """V11：_num 非空时与 raw 语义一致（规范化后相等或包含即通过）。"""
    if num is None:
        return True
    if not isinstance(raw, str) or is_missing(raw):
        return False
    if isinstance(num, float) and num.is_integer():
        num_s = str(int(num))
    else:
        num_s = str(num)
    raw_norm = raw.replace(' ', '')
    return num_s in raw_norm


def validate_record(obj: Dict, line_no: Optional[int] = None) -> List[Issue]:
    """按 V2–V13 校验一条记录（V1 JSON 可解析、V6 全库唯一性由命令层负责）。"""
    issues: List[Issue] = []

    # V2 顶层键集合严格相等
    top_keys = set(obj.keys())
    if top_keys != set(TOP_LEVEL_KEYS):
        issues.append(Issue("V2", "error", None,
                           f"顶层键集合不符：多={sorted(top_keys - set(TOP_LEVEL_KEYS))} "
                           f"少={sorted(set(TOP_LEVEL_KEYS) - top_keys)}", line_no))
        return issues
    meta = obj["metadata"]
    if not isinstance(meta, dict):
        issues.append(Issue("V2", "error", "metadata", "metadata 不是对象", line_no))
        return issues

    # V3 metadata 键集合严格相等（逐行多/少键均违规）
    mk = set(meta.keys())
    if mk != set(METADATA_KEYS):
        issues.append(Issue("V3", "error", None,
                           f"metadata 键集合不符：多={sorted(mk - set(METADATA_KEYS))} "
                           f"少={sorted(set(METADATA_KEYS) - mk)}", line_no))
        return issues

    # V4 类型声明
    for k in METADATA_KEYS:
        if not _type_ok(k, meta[k]):
            issues.append(Issue("V4", "error", k, f"类型不符契约（值={type(meta[k]).__name__}）", line_no))

    # V5 必需键非缺失
    for k in REQUIRED_NON_EMPTY:
        if is_missing(meta[k]):
            issues.append(Issue("V5", "error", k, "必需键缺失", line_no))

    # V6（记录内部分）id 为 int 且与顶层一致；全库唯一性由命令层跨行判定
    if not _is_int(meta["admission_data_id"]) or meta["admission_data_id"] != obj["admission_data_id"]:
        issues.append(Issue("V6", "error", "admission_data_id",
                            "id 非 int 或与顶层不一致", line_no))

    # V7 text 非空且无占位词
    t = obj["text"]
    if not isinstance(t, str) or is_missing(t):
        issues.append(Issue("V7", "error", "text", "text 为空或非字符串", line_no))
    else:
        for bad in ("null", "None", "历年"):
            if bad in t:
                issues.append(Issue("V7", "error", "text", f"text 含违禁字样 '{bad}'", line_no))
                break

    # V8 exam_type 枚举
    if meta["exam_type"] not in EXAM_TYPE_ENUM:
        issues.append(Issue("V8", "error", "exam_type", f"枚举外值：{meta['exam_type']!r}", line_no))

    # V9 年份合理
    y = meta["admission_year"]
    if not _is_int(y) or not (1900 <= y <= 2100):
        issues.append(Issue("V9", "error", "admission_year", f"非法年份：{y!r}", line_no))

    # V10 类别码与显示名成对
    ct_miss = is_missing(meta["candidate_type"])
    ctd_miss = is_missing(meta["candidate_type_display"])
    if ct_miss != ctd_miss:
        issues.append(Issue("V10", "error", "candidate_type",
                            "candidate_type 与 candidate_type_display 未同时非缺失", line_no))

    # V11 数值一致性（_num 非空时）
    pairs = (("planned_enrollment", "planned_enrollment_num"), ("highest_score", "highest_score_num"),
             ("lowest_score", "lowest_score_num"), ("average_score", "average_score_num"),
             ("admission_rank", "admission_rank_num"), ("tuition_fee", "tuition_fee_num"))
    for raw_k, num_k in pairs:
        if not is_missing(meta[num_k]) and not _num_consistent(meta[num_k], meta[raw_k]):
            issues.append(Issue("V11", "warning", num_k,
                                f"{num_k}={meta[num_k]!r} 与 {raw_k}={meta[raw_k]!r} 不一致", line_no))

    # V12 BC-1 静默：VE 位次缺失为业务前提，不产生任何 Issue
    rank_missing = is_missing(meta["admission_rank"]) and is_missing(meta["admission_rank_num"])
    if meta["exam_type"] == "VE" and rank_missing:
        pass  # 静默条款（硬要求），不得在此添加 Issue

    # V13 BC-1 反向：GK 位次缺失 → warning（人工确认，非自动失败）
    if meta["exam_type"] in RANK_EXPECTED_NON_EMPTY_EXAM_TYPES and rank_missing:
        issues.append(Issue("V13", "warning", "admission_rank", "GK 记录位次缺失（需人工确认）", line_no))

    return issues
