# -*- coding: utf-8 -*-

"""M4-6 · 方案导出服务层（PlanExportService）。

由 workflow/views/PlanExportView.py 的纯渲染逻辑**逐行搬运**而来（不改版式）：
- 三格式渲染器 render_pdf / render_word / render_excel —— HTTP 视图与 agent 工具**同源同签名**；
- get_report_content —— AIGC 优先 + 模板降级；新增 `source` 键（'aigc'|'template'），
  供工具侧如实回报来源（不影响既有调用方按键取 title/content）；
- display_name / _cell —— §二·之补 的 None 兜底（本批唯一允许的逻辑改动）；
- export_filename —— 格式→后缀**唯一映射点**（pdf→.pdf / word→.docx / excel→.xlsx），
  工具层与视图层不得再写第二张表；
- build_export —— 对外统一入口，返回 bytes/filename/content_type/report_source/size_bytes/ext。

🔴 本层只做纯渲染 + 报告取数：不写库、不写文件、不吞异常（渲染异常原样抛给调用方，
由视图决定 500/503、由工具决定 ToolError）。
"""

import logging

# 🔴 DATA-6c-OC-3：常量必须先于下方 ai_analysis 导入定义。
# ai_analysis.services.__init__ → PlanGenerator 会回头 import 本常量，
# 若常量在此处尚未绑定，则「先 import 本模块」方向会 ImportError（循环导入）。
DISPLAY_NAME_FALLBACK = '考生'

from ai_analysis.services.ReportGenerator import AIGCReportGenerator

logger = logging.getLogger(__name__)

# 格式→文件后缀唯一映射表（全项目单点，视图/工具共用）
_EXT = {'pdf': 'pdf', 'word': 'docx', 'excel': 'xlsx'}


def _cell(v) -> str:
    """docx 单元格只接受 str；None/非字符串统一转展示值。"""
    return '' if v is None else str(v)


def display_name(plan) -> str:
    """学员姓名展示名。DB 里 name 可能为空（当前 8/8 全空），一律回退占位符。"""
    return ((plan.student.name if plan.student else '') or '').strip() or DISPLAY_NAME_FALLBACK


def export_filename(plan, fmt) -> str:
    """对外文件名：志愿方案_{plan.id}_{display_name(plan)}.{pdf|docx|xlsx}"""
    if fmt not in _EXT:
        raise ValueError("不支持的导出格式：%s（支持 %s）" % (fmt, sorted(_EXT)))
    return "志愿方案_%s_%s.%s" % (plan.id, display_name(plan), _EXT[fmt])


def get_report_content(plan) -> dict:
    """
    获取报告内容（已对接 AIGC）

    优先从 ai_analysis 模块获取千问生成的个性化报告；如果生成失败，降级为模板化文本。

    Returns:
        dict: {title, content, highlights, suggestions, source}
        source ∈ {'aigc', 'template'}（M4-6 新增键，供工具侧如实回报）
    """
    logger.debug("开始获取报告内容", extra={
        'plan_id': plan.id,
        'fallback_enabled': True
    })

    try:
        generator = AIGCReportGenerator()
        report_data = generator.generate_report(plan, 'IN')
        logger.info("成功从AIGC服务获取报告内容", extra={
            'plan_id': plan.id,
            'content_length': len(report_data.get('content', ''))
        })
        return {**report_data, 'source': 'aigc'}
    except Exception as e:
        logger.warning("AIGC报告生成失败，使用降级方案", exc_info=True, extra={
            'plan_id': plan.id,
            'error_type': type(e).__name__,
            'error_message': str(e)
        })
        return {
            'title': '志愿方案解读报告',
            'content': get_template_report_content(plan),
            'highlights': [],
            'suggestions': [],
            'source': 'template',
        }


def get_template_report_content(plan) -> str:
    """获取模板化的报告内容（降级方案）"""
    logger.debug("生成模板化报告内容", extra={
        'plan_id': plan.id,
        'plan_name': plan.name,
        'student_id': plan.student.id
    })

    student = plan.student
    content = plan.content if isinstance(plan.content, dict) else {}
    optimal_plan = content.get('optimal_plan', [])

    template = f"""
        【考生概况】
        {display_name(plan)}同学，{student.get_candidate_type_display()}考生，考试类型：{student.get_exam_type_display()}。
        成绩：{student.score or '未填写'}分，位次：{str(student.rank) if student.rank else '未填写'}名。
        
        【方案概况】
        本方案名称：{plan.name}，方案类型：{plan.get_type_display()}。
        方案共包含{len(optimal_plan)}个志愿。
        
        【梯度分布】
        """
    # 添加梯度分布信息
    gradient_dist = content.get('gradient_distribution', {})
    if gradient_dist:
        rush = gradient_dist.get('rush', {})
        stable = gradient_dist.get('stable', {})
        safe = gradient_dist.get('safe', {})

        if rush.get('count', 0) > 0:
            template += f"冲刺院校{rush['count']}个（{rush.get('percentage', 0)}%），"
        if stable.get('count', 0) > 0:
            template += f"稳妥院校{stable['count']}个（{stable.get('percentage', 0)}%），"
        if safe.get('count', 0) > 0:
            template += f"保底院校{safe['count']}个（{safe.get('percentage', 0)}%）。"

    template += "\n\n【重点推荐】\n"

    # 添加前 3 个志愿
    for i, vol in enumerate(optimal_plan[:3], 1):
        university = vol.get('university_name', '未知')
        major = vol.get('major_name', '未知')
        gradient = vol.get('gradient_label', '')

        template += f"{i}. {university} - {major}"
        if gradient:
            parts = []
            if gradient:
                parts.append(gradient)
            template += f"（{', '.join(parts)}）"
        template += "\n"

    template += "\n【温馨提示】\n"
    template += "本方案基于历年录取数据和考生偏好智能生成，仅供参考。\n"
    template += "建议结合考生实际情况和最新招生政策进行适当调整。\n"

    return template


def render_pdf(plan, report_content) -> tuple:
    """渲染 PDF（文字部分）。返回 (bytes, content_type)。异常原样抛（含 ImportError）。"""
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import cm
    from reportlab.lib import colors
    from io import BytesIO

    # 中文字体：解析单点在 workflow/services/ExportFonts.py（延迟 import，与上方 reportlab 一致）
    from .ExportFonts import resolve_pdf_font
    font_name = resolve_pdf_font()

    buffer = BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4)
    elements = []
    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        name='Title',
        parent=styles['Heading1'],
        fontName=font_name,
        fontSize=18,
        alignment=1,
        spaceAfter=20
    )

    normal_style = ParagraphStyle(
        name='Normal',
        parent=styles['Normal'],
        fontName=font_name,
        fontSize=12,
        spaceAfter=10
    )

    elements.append(Paragraph("志愿方案分析报告", title_style))
    elements.append(Spacer(1, 0.5*cm))

    student = plan.student
    elements.append(Paragraph("一、考生基本信息",
                            ParagraphStyle('Heading', parent=styles['Heading2'],
                                         fontName=font_name, fontSize=14)))

    info_data = [
        ['姓名', display_name(plan)],
        ['性别', '男' if student.gender == 'M' else '女'],
        ['考试类型', '普通高考' if student.exam_type == 'GK' else '高职分类考试'],
        ['考生类别', student.get_candidate_type_display()],
        ['成绩', student.score or '未填写'],
        ['位次', str(student.rank) if student.rank else '未填写'],
        ['再选科目', student.optional_subjects or '无'],
        ['体检情况', student.health_restrictions or '无特殊限制'],
    ]

    info_table = Table(info_data, colWidths=[4*cm, 10*cm])
    info_table.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (-1, -1), font_name),
        ('FONTSIZE', (0, 0), (-1, -1), 11),
        ('BACKGROUND', (0, 0), (-1, -1), colors.lightgrey),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
    ]))
    elements.append(info_table)
    elements.append(Spacer(1, 0.5*cm))

    elements.append(Paragraph("二、方案基本信息",
                            ParagraphStyle('Heading', parent=styles['Heading2'],
                                         fontName=font_name, fontSize=14)))

    scheme_data = [
        ['方案名称', plan.name],
        ['方案类型', plan.get_type_display()],
        ['创建时间', plan.created_at.strftime('%Y-%m-%d %H:%M') if plan.created_at else '未知'],
        ['是否最终版', '是' if plan.is_final else '否'],
    ]

    scheme_table = Table(scheme_data, colWidths=[4*cm, 10*cm])
    scheme_table.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (-1, -1), font_name),
        ('FONTSIZE', (0, 0), (-1, -1), 11),
        ('BACKGROUND', (0, 0), (0, -1), colors.lightgrey),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
    ]))
    elements.append(scheme_table)
    elements.append(Spacer(1, 0.5*cm))

    elements.append(Paragraph("三、方案解读",
                            ParagraphStyle('Heading', parent=styles['Heading2'],
                                         fontName=font_name, fontSize=14)))

    elements.append(Paragraph(report_content['content'].replace('\n', '<br/>'), normal_style))
    elements.append(Spacer(1, 0.5*cm))

    content = plan.content if isinstance(plan.content, dict) else {}
    optimal_plan = content.get('optimal_plan', [])

    if optimal_plan:
        elements.append(Paragraph("四、重点志愿推荐（前 5 个）",
                                ParagraphStyle('Heading', parent=styles['Heading2'],
                                             fontName=font_name, fontSize=14)))

        vol_data = [['序号', '院校', '专业', '梯度']]
        for vol in optimal_plan[:5]:
            vol_data.append([
                str(vol.get('volunteer_index', '')),
                vol.get('university_name', ''),
                vol.get('major_name', ''),
                vol.get('gradient_label', '')
            ])

        vol_table = Table(vol_data, colWidths=[2*cm, 5*cm, 5*cm, 3*cm])
        vol_table.setStyle(TableStyle([
            ('FONTNAME', (0, 0), (-1, -1), font_name),
            ('FONTSIZE', (0, 0), (-1, -1), 10),
            ('BACKGROUND', (0, 0), (-1, 0), colors.lightgrey),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ]))
        elements.append(vol_table)

    doc.build(elements)
    return buffer.getvalue(), 'application/pdf'


def render_word(plan, report_content) -> tuple:
    """渲染 Word（文字部分）。返回 (bytes, content_type)。"""
    from docx import Document
    from docx.shared import Pt, Cm
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from io import BytesIO

    doc = Document()

    heading = doc.add_heading('志愿方案分析报告', level=1)
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER

    doc.add_heading('一、考生基本信息', level=2)
    student = plan.student

    table = doc.add_table(rows=8, cols=2)
    table.style = 'Table Grid'

    info_data = [
        ('姓名', display_name(plan)),
        ('性别', '男' if student.gender == 'M' else '女'),
        ('考试类型', '普通高考' if student.exam_type == 'GK' else '高职分类考试'),
        ('考生类别', student.get_candidate_type_display()),
        ('成绩', student.score or '未填写'),
        ('位次', str(student.rank) if student.rank else '未填写'),
        ('再选科目', student.optional_subjects or '无'),
        ('体检情况', student.health_restrictions or '无特殊限制'),
    ]

    for i, (label, value) in enumerate(info_data):
        row = table.rows[i].cells
        row[0].text = _cell(label)
        row[1].text = _cell(value)
        row[0].paragraphs[0].runs[0].bold = True

    doc.add_heading('二、方案基本信息', level=2)
    scheme_table = doc.add_table(rows=4, cols=2)
    scheme_table.style = 'Table Grid'

    scheme_data = [
        ('方案名称', plan.name),
        ('方案类型', plan.get_type_display()),
        ('创建时间', plan.created_at.strftime('%Y-%m-%d %H:%M') if plan.created_at else '未知'),
        ('是否最终版', '是' if plan.is_final else '否'),
    ]

    for i, (label, value) in enumerate(scheme_data):
        row = scheme_table.rows[i].cells
        row[0].text = _cell(label)
        row[1].text = _cell(value)
        row[0].paragraphs[0].runs[0].bold = True

    doc.add_heading('三、方案解读', level=2)
    doc.add_paragraph(report_content['content'])

    content = plan.content if isinstance(plan.content, dict) else {}
    optimal_plan = content.get('optimal_plan', [])

    if optimal_plan:
        doc.add_heading('四、重点志愿推荐（前 5 个）', level=3)
        vol_table = doc.add_table(rows=min(6, len(optimal_plan)+1), cols=4)
        vol_table.style = 'Table Grid'

        headers = ['序号', '院校', '专业', '梯度']
        header_row = vol_table.rows[0].cells
        for i, header in enumerate(headers):
            header_row[i].text = _cell(header)
            header_row[i].paragraphs[0].runs[0].bold = True

        for i, vol in enumerate(optimal_plan[:5]):
            row = vol_table.rows[i+1].cells
            row[0].text = _cell(vol.get('volunteer_index', i+1))
            row[1].text = _cell(vol.get('university_name', ''))
            row[2].text = _cell(vol.get('major_name', ''))
            row[3].text = _cell(vol.get('gradient_label', ''))

    buffer = BytesIO()
    doc.save(buffer)
    return buffer.getvalue(), 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'


_BAND_CN = {'pillow': '垫', 'rush': '冲', 'safe': '保', 'stable': '稳'}


def _col_letter(idx: int) -> str:
    """列序号（1-based）→ Excel 列字母（1→A，26→Z，27→AA）。"""
    letters = ''
    while idx > 0:
        idx, rem = divmod(idx - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _excel_row_values(vol, seq_fallback, is_ve):
    """把方案行归一化为 Excel 一行的单元格值。

    兼容两套行结构：AI 生成（volunteer_index / gradient / gradient_label）
    与编辑器直落（seq / band）。空值统一落「—」，与 UI 的 dashFormatter 一致。
    专业代码口径与 plan.vue 的 pickMajorCode 相同（去掉与之重复的招生代码前缀）。
    """
    def pick(*keys):
        for k in keys:
            v = vol.get(k)
            if v is not None and str(v).strip() != '':
                return v
        return None

    def show(v):
        return '—' if v is None else str(v).strip()

    band_code = str(pick('band', 'gradient') or '').strip()
    band_cn = _BAND_CN.get(band_code) or str(pick('gradient_label') or '—')

    seq = pick('seq', 'volunteer_index')
    project_code = pick('project_code', 'admission_code')
    major_code = pick('major_code')
    if major_code is not None and project_code is not None:
        mc, pc = str(major_code).strip(), str(project_code).strip()
        if pc and len(mc) > len(pc) and mc.startswith(pc):
            major_code = mc[len(pc):]

    values = [
        band_cn,
        show(seq if seq is not None else seq_fallback),
        show(project_code),
        show(pick('project_name')),
        show(major_code),
        show(pick('major_name')),
        show(pick('plan_y')),
        show(pick('plan_prev')),
        show(pick('prev_highest')),
        show(pick('prev_lowest')),
        show(pick('prev_average')),
        show(pick('prev_rank')),
        show(pick('tuition')),
    ]
    if not is_ve:
        values.extend([show(pick('ref_score')), show(pick('ref_rank'))])
    return values


def _set_widths(ws, columns):
    """为「母头合并」覆盖的列设置统一宽度（单列宽已在表头阶段按定义设置）。"""
    col = 1
    for _name, sub in columns:
        if isinstance(sub, list):
            for k in range(len(sub)):
                ws.column_dimensions[_col_letter(col + k)].width = 14
            col += len(sub)
        else:
            col += 1


def render_excel(plan) -> tuple:
    """渲染 Excel（数据部分：模拟志愿表）。返回 (bytes, content_type)。"""
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from .ExportFonts import get_excel_font_name
    from io import BytesIO

    wb = Workbook()
    ws = wb.active
    ws.title = "模拟志愿表"

    excel_font = get_excel_font_name()
    title_font = Font(name=excel_font, size=16, bold=True)
    header_font = Font(name=excel_font, size=11, bold=True)
    normal_font = Font(name=excel_font, size=10)
    center_alignment = Alignment(horizontal='center', vertical='center')
    left_alignment = Alignment(horizontal='left', vertical='center')
    gray_fill = PatternFill(start_color='DDDDDD', end_color='DDDDDD', fill_type='solid')
    thin_border = Border(
        left=Side(style='thin'),
        right=Side(style='thin'),
        top=Side(style='thin'),
        bottom=Side(style='thin')
    )

    student = plan.student
    is_ve = (student.exam_type or '').strip() == 'VE'

    # T45d（2026-11-14 Lzy 裁定）：Excel 表头必须与工作台志愿表一致。
    # 年份口径与候选池 / 报告同源：考生届次年在库内则用它，否则用库内最新年（见 rag_search_service._attach_ref）。
    from core_data.models import AdmissionCode
    _years = set(AdmissionCode.objects.values_list('admission_year', flat=True).distinct())
    data_year = None
    if _years:
        data_year = (student.admission_year if student.admission_year in _years else max(_years))
    prev_year = (data_year - 1) if data_year else None

    # 列定义：(组名 或 单列名, 子列名列表 或 列宽)。与 volunteer-table.vue 的 buildColumns 一一对应，
    # 「操作」列不导出（纯 UI 动作）。
    columns = [
        ('档位', 8),
        ('志愿号', 8),
        ('招生代码', 12),
        ('招生项目名称', 28),
        ('专业代码', 12),
        ('专业名称', 26),
        ('招生计划', [str(data_year), str(prev_year)]),
        (f'{prev_year} 年录取数据', ['最高分', '最低分', '平均分', '投档位次']),
        ('学费', 10),
    ]
    if not is_ve:   # VE 无一分一段表，「{Y} 年参考数据」两列不渲染（与 UI 同口径）
        # 位置与 UI 一致：插在「学费」之前（volunteer-table.vue buildColumns 的 splice 落点）
        columns.insert(len(columns) - 1, (f'{data_year} 年参考数据', ['最低分', '参考位次']))

    total_cols = 0
    for _, sub in columns:
        total_cols += len(sub) if isinstance(sub, list) else 1

    last_col_letter = _col_letter(total_cols)
    ws.merge_cells(f'A1:{last_col_letter}1')
    title_cell = ws['A1']
    title_cell.value = f"志愿方案模拟填报表 - {display_name(plan)}"
    title_cell.font = title_font
    title_cell.alignment = center_alignment

    basic_info = [
        ['考生姓名:', display_name(plan), '考试类型:', '普通高考' if student.exam_type == 'GK' else '高职分类考试'],
        ['考生类别:', student.get_candidate_type_display(), '成绩:', student.score or '未填写'],
        ['位次:', str(student.rank) if student.rank else '未填写', '再选科目:', student.optional_subjects or '无'],
    ]

    for i, row_data in enumerate(basic_info, start=3):
        for j, cell_value in enumerate(row_data, start=1):
            cell = ws.cell(row=i, column=j, value=cell_value)
            cell.font = normal_font
            cell.border = thin_border
            if j % 2 == 1:
                cell.fill = gray_fill
            cell.alignment = center_alignment

    ws.row_dimensions[7].height = 10

    # ---- 两行表头：第 8 行大表头、第 9 行子表头 ----
    col_idx = 1
    for name, sub in columns:
        if isinstance(sub, list):
            start, end = col_idx, col_idx + len(sub) - 1
            ws.merge_cells(start_row=8, start_column=start, end_row=8, end_column=end)
            cell = ws.cell(row=8, column=start, value=name)
            cell.font = header_font
            cell.alignment = center_alignment
            cell.fill = gray_fill
            cell.border = thin_border
            for k, sub_name in enumerate(sub):
                c = ws.cell(row=9, column=start + k, value=sub_name)
                c.font = header_font
                c.alignment = center_alignment
                c.fill = gray_fill
                c.border = thin_border
            for c in range(start, end + 1):
                ws.cell(row=8, column=c).border = thin_border
            col_idx = end + 1
        else:
            ws.merge_cells(start_row=8, start_column=col_idx, end_row=9, end_column=col_idx)
            cell = ws.cell(row=8, column=col_idx, value=name)
            cell.font = header_font
            cell.alignment = center_alignment
            cell.fill = gray_fill
            cell.border = thin_border
            ws.cell(row=9, column=col_idx).border = thin_border
            ws.column_dimensions[_col_letter(col_idx)].width = sub
            col_idx += 1

    content = plan.content if isinstance(plan.content, dict) else {}
    optimal_plan = content.get('optimal_plan', [])

    for row_idx, vol in enumerate(optimal_plan, start=10):
        values = _excel_row_values(vol, row_idx - 9, is_ve)
        for col, value in enumerate(values, start=1):
            cell = ws.cell(row=row_idx, column=col, value=value)
            cell.font = normal_font
            cell.alignment = center_alignment
            cell.border = thin_border

    # 未在表头阶段设置宽度的列（合并母头覆盖的列）按子列数平均分配
    _set_widths(ws, columns)

    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue(), 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'


def build_export(plan, fmt) -> dict:
    """统一导出入口（视图与工具共用）。fmt ∈ {'pdf','word','excel'}（与 schema enum 同集合）。

    返回 {bytes, filename, content_type, report_source, size_bytes, ext}；
    渲染异常原样抛（由调用方决定 500/503/ToolError）。
    excel 不渲染报告正文 ⇒ 不调 get_report_content（避免无必要的 AIGC 副作用），
    report_source 为 None（如实表达"该格式不含报告正文"）。
    """
    if fmt not in _EXT:
        raise ValueError("不支持的导出格式：%s（支持 %s）" % (fmt, sorted(_EXT)))
    if fmt == 'excel':
        data, content_type = render_excel(plan)
        report_source = None
    else:
        report = get_report_content(plan)
        if fmt == 'pdf':
            data, content_type = render_pdf(plan, report)
        else:
            data, content_type = render_word(plan, report)
        report_source = report.get('source')
    return {
        'bytes': data,
        'filename': export_filename(plan, fmt),
        'content_type': content_type,
        'report_source': report_source,
        'size_bytes': len(data),
        'ext': _EXT[fmt],
    }
