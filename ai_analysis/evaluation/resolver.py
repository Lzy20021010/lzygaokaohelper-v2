# -*- coding: utf-8 -*-
"""M4-1a 评测集反查模块（🔴 只读）。

红线（词 §五）：只发 ORM 读查询；不写库、不调 LLM、不做模糊匹配、不硬编码 candidate_type 清单。
"""
from core_data.models import AdmissionData, AdmissionMajorCode


def valid_candidate_types(admission_year: int, exam_type: str) -> set:
    """该年份 + 考试类型下，库内真实出现过的 candidate_type 集合（词 §4.3）。

    🔴 必须查库：素材卡 v2.2 明写「VE 2023 全库只有 GS」而 2024/2025 有 30 个细分码，
    硬编码清单会把 2023×VE 的合法案例误杀——约束由数据自己表达。
    返回空集 ⇒ 库内无「该年 × 该类型」数据，调用方须将该行判 unverifiable，不得放行。
    末尾 .order_by() 置空为必需：清掉 Meta.ordering，防止默认排序列混入 DISTINCT
    （DATA-9 L1 教训）。
    """
    rows = AdmissionMajorCode.objects.filter(
        admission_code__admission_year=admission_year,
        admission_code__exam_type=exam_type,
    ).values_list('candidate_type', flat=True).distinct().order_by()
    return {c for c in rows if c}


def resolve_expected_hits(university_name: str, major_name: str,
                          admission_year: int, candidate_type: str) -> tuple:
    """四元组（院校名+专业名+年份+candidate_type）反查 admission_data_id 候选集，升序去重。

    🔴 反查路径是四段 join（词 §2.1，PM 实测三个易错字段名）：
      AdmissionData.admission_major -> AdmissionMajorCode
        ├─ .admission_code -> AdmissionCode(.admission_year/.exam_type/.university->University.name)
        ├─ .major -> MajorCatalog.major_name   （🔴 不是 .name）
        └─ .candidate_type
    🔴 候选集而非唯一 id：定向/常规等不同招生项目会使四元组仍命中多条（§2.2，W-12
       多命中陷阱的业务事实，不是脏数据）。「∈ 候选集即命中」的语义留给 M4-2。
    🔴 精确匹配：禁用 major_name__contains 之类模糊查询——PM 实测 contains 会把 4 条
       扩成 16 条，期望集虚胖 ⇒ M4-2 命中率虚高（§4.4 红线 4）。
    只取 values_list('id')，不 select_related 拉全对象（§4.4）。
    """
    ids = AdmissionData.objects.filter(
        admission_major__major__major_name=major_name,
        admission_major__admission_code__university__name=university_name,
        admission_major__admission_code__admission_year=admission_year,
        admission_major__candidate_type=candidate_type,
    ).values_list('id', flat=True)
    return tuple(sorted(set(ids)))
