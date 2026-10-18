# -*- coding: utf-8 -*-

"""M3-2 · 梯度/方案工具（2 真实 ＋ 1 占位）：只读组装，绝不写任何业务表。

对接面（M3 实施方案 §3.6，上游签名/返回结构不可变、只调用）：
    ai_analysis.services.GradientCalculator.GradientCalculator（calculate）
    ai_analysis.services.PlanGenerator.HungarianPlanGenerator（get_all_reference_data）
模型（只读查询）：workflow.models.Student；
    core_data.models.AdmissionMajorCode（招生专业实际类名）；
    core_data.models.AdmissionData.admission_major → AdmissionMajorCode。
- calc_gradient：返回上游 8 键原样（只增不减；VE 走 BC-1 method=manual 不报错）。
- batch_fill：候选行注入 gradient，参考集对齐后按档位序（冲→稳→保）稳定排序；
  🔴 绝不写 Plan 表（写库属 M3-6 HITL 确认后的独立步骤），顶部带未落库 note。
- export_report：依赖 M4-6，本步仅注册契约（ready=False，调用即 ToolNotReadyError）。
上游参数错误（GradientParamsError）→ ToolError（非法参数不执行，留原文）。
"""

from ai_analysis.services.GradientCalculator import GradientCalculator, GradientParamsError
from ai_analysis.services.PlanGenerator import HungarianPlanGenerator
from core_data.models import AdmissionData, AdmissionMajorCode
from workflow.models import Plan, Student

from datetime import datetime

from .base import ToolError, ToolNotReadyError, wrap_tool

# 梯度档位序（冲→稳→保）；未定档（None 等）排最后；stable sort 保持行内原序
_GRADIENT_BAND_ORDER = {"rush": 0, "stable": 1, "safe": 2}

SCHEMA_CALC_GRADIENT = {
    "type": "object",
    "required": ["student_id", "admission_major_id"],
    "properties": {
        "student_id": {"type": "integer", "minimum": 1},
        "admission_major_id": {"type": "integer", "minimum": 1,
                               "description": "招生专业 id（core_data.AdmissionMajorCode）"},
        "year": {"type": "integer", "minimum": 1900, "maximum": 2100,
                 "description": "缺省取该专业招生代码年份"},
        "gradient_params": {"type": "object",
                            "description": "梯度参数（profile/gap_ranges/lookback_years/gap_aggregate；上游校验）"},
    },
}

SCHEMA_BATCH_FILL = {
    "type": "object",
    "required": ["student_id", "rows"],
    "properties": {
        "student_id": {"type": "integer", "minimum": 1},
        "rows": {"type": "array", "items": {"type": "object"},
                 "description": "候选志愿行（每行必含 admission_data_id；缺 admission_major_id 将按库内真值补齐）"},
        "plan_name": {"type": "string"},
        "risk_preference": {"type": "string", "enum": ["conservative", "balanced", "aggressive"]},
        "gradient_params": {"type": "object"},
    },
}

SCHEMA_EXPORT_REPORT = {
    "type": "object",
    "required": ["plan_id", "export_format"],
    "properties": {
        "plan_id": {"type": "integer", "minimum": 1},
        # 🔴 与 HTTP 视图 / build_export 同一集合；顺序按 pdf,word,excel（与视图分支顺序一致）
        "export_format": {"type": "string", "enum": ["pdf", "word", "excel"]},
    },
}


def _get_student(student_id):
    try:
        return Student.objects.get(id=int(student_id))
    except (Student.DoesNotExist, TypeError, ValueError):
        raise ToolError("student_id=%s 不存在" % student_id)


def _get_admission_major(major_id):
    try:
        return AdmissionMajorCode.objects.get(id=int(major_id))
    except (AdmissionMajorCode.DoesNotExist, TypeError, ValueError):
        raise ToolError("admission_major_id=%s 不存在" % major_id)


def _calc_gradient(student, am, year=None, gradient_params=None):
    try:
        return GradientCalculator().calculate(
            student=student, admission_major=am, year=year,
            score=student.score, rank=student.rank, gradient_params=gradient_params)
    except GradientParamsError as e:
        raise ToolError("gradient_params 被上游拒绝：%s" % e) from e


@wrap_tool(SCHEMA_CALC_GRADIENT,
           "计算单个招生专业对该考生的梯度（上游返回结构原样透传，键只增不减；"
           "VE 按 BC-1 method=manual 不报错）；只读、无写库")
def calc_gradient(student_id, admission_major_id, year=None, gradient_params=None):
    student = _get_student(student_id)
    am = _get_admission_major(admission_major_id)
    return _calc_gradient(student, am, year=year, gradient_params=gradient_params)


@wrap_tool(SCHEMA_BATCH_FILL,
           "候选志愿行组装：逐行 admission_data_id→AdmissionData→招生专业→注入 gradient 8 键，"
           "与考生参考集对齐（in_reference/reference_index）并按冲→稳→保档位稳定排序；"
           "只读，绝不写 Plan 表（写库属 M3-6 HITL）")
def batch_fill(student_id, rows, plan_name=None, risk_preference=None, gradient_params=None):
    student = _get_student(student_id)
    filled = []
    for i, row in enumerate(rows):
        if "admission_data_id" not in row:
            raise ToolError("rows[%d] 缺少必填键 admission_data_id" % i)
        aid = row["admission_data_id"]
        try:
            ad = AdmissionData.objects.get(id=int(aid))
        except (AdmissionData.DoesNotExist, TypeError, ValueError):
            raise ToolError("admission_data_id=%s 不存在" % aid)
        am = ad.admission_major
        if row.get("admission_major_id") is not None:
            try:
                provided = int(row["admission_major_id"])
            except (TypeError, ValueError):
                raise ToolError("rows[%d].admission_major_id=%r 不是整数" % (i, row["admission_major_id"]))
            if provided != int(am.id):
                raise ToolError("rows[%d].admission_major_id=%s 与 admission_data_id=%s 的库内招生专业 %s 不一致"
                                % (i, provided, ad.id, am.id))
        out = dict(row)
        out["admission_data_id"] = int(ad.id)
        out["admission_major_id"] = int(am.id)          # 缺失→按库内真值补齐
        out["gradient"] = _calc_gradient(student, am, gradient_params=gradient_params)
        filled.append(out)
    # 参考集对齐（只读）：HungarianPlanGenerator 提供该考生参考候选集，仅标注
    # 行归属与建议志愿号；上游失败→显式降级声明（reference_error），不阻断组装、不编造。
    ref_index, ref_error = {}, None
    try:
        reference = HungarianPlanGenerator().get_all_reference_data(
            student, gradient_params=gradient_params) or []
        for item in reference:
            mid = item.get("admission_major_id")
            if mid is not None:
                ref_index.setdefault(int(mid), item.get("index"))
    except Exception as e:
        ref_error = "%s: %s" % (type(e).__name__, e)
    for out in filled:
        if ref_error is None:
            out["in_reference"] = out["admission_major_id"] in ref_index
            out["reference_index"] = ref_index.get(out["admission_major_id"])
        else:
            out["in_reference"] = None
            out["reference_index"] = None
    filled.sort(key=lambda r: _GRADIENT_BAND_ORDER.get(
        (r.get("gradient") or {}).get("gradient"), len(_GRADIENT_BAND_ORDER)))
    result = {
        "plan_name": plan_name or "未命名方案",
        "risk_preference": risk_preference or "balanced",
        "total": len(filled),
        "rows": filled,
        "note": "候选行，未落库；写库须经人工确认（M3-6 HITL），本工具绝不写 Plan 表",
    }
    if ref_error is not None:
        result["reference_error"] = "参考集对齐失败，已降级为仅梯度排序：%s" % ref_error
    return result


@wrap_tool(SCHEMA_EXPORT_REPORT,
           "方案报告导出（pdf/word/excel）：按 plan_id 生成报告文件并落盘到 exports/，"
           "返回文件名/体积/来源（aigc 或 template）；导出成功由编排层迁移 已确认→已导出",
           side_effect=True, ready=True)
def export_report(plan_id, export_format):
    """M4-6 真实化：渲染复用 workflow/services（与 HTTP 视图同源），落盘 exports/。

    🔴 格式集合与后缀映射唯一来源 = 服务层 _EXT（schema enum 管枚举，工具层
    不再写第二张表）；不吞渲染/落盘异常；返回值禁 degraded/count 键（防触发重规划）。
    """
    from pathlib import Path

    from django.conf import settings

    from workflow.services import PlanExportService

    plan = Plan.objects.select_related('student').filter(id=int(plan_id)).first()
    if plan is None:
        raise ToolError("plan_id=%s 不存在" % plan_id)

    try:
        built = PlanExportService.build_export(plan, export_format)
    except Exception as e:
        raise ToolError("%s 渲染失败：%s: %s" % (export_format.upper(), type(e).__name__, e)) from e

    try:
        export_dir = Path(settings.BASE_DIR) / 'exports'
        export_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        stored_name = "plan%d_%s.%s" % (int(plan_id), ts, built['ext'])   # 后缀取服务层 ext（单点映射）
        out_path = export_dir / stored_name
        out_path.write_bytes(built['bytes'])
        relative_path = "exports/%s" % stored_name
        size_on_disk = out_path.stat().st_size
    except Exception as e:
        raise ToolError("%s 落盘失败：%s: %s" % (export_format.upper(), type(e).__name__, e)) from e

    fmt_label = {'pdf': 'PDF', 'word': 'Word', 'excel': 'Excel'}.get(export_format, export_format)  # 展示名（非后缀映射，后缀单点在服务层）
    size_kb = '%.1f' % (size_on_disk / 1024.0)
    return {
        "exported": True,
        "plan_id": int(plan_id),
        "export_format": export_format,
        "download_name": built['filename'],
        "stored_name": stored_name,
        "relative_path": relative_path,
        "size_bytes": size_on_disk,
        "content_type": built['content_type'],
        "report_source": built['report_source'],
        "download_endpoint": "POST /workflow/api/plans/%d/export/?export_format=%s" % (int(plan_id), export_format),
        "status_after": "已导出",
        "message": "已导出 %s（%s KB），方案状态 已确认 → 已导出" % (fmt_label, size_kb),
    }