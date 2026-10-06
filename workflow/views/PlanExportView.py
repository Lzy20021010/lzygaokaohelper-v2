from django.http import HttpResponse
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied
from ai_analysis.services.ReportGenerator import AIGCReportGenerator
from . import BaseWorkflowView
from ..models import Plan
from ..permissions import WorkflowAccessPermission, IsConsultantOrAdmin
import logging

logger = logging.getLogger(__name__)

class PlanExportView(BaseWorkflowView, APIView):
    """
    志愿方案报告生成与导出视图
    
    功能：
    1. PDF/Word 格式导出（文字部分：考生信息 + 方案解读）
    2. Excel 格式导出（数据部分：模拟志愿表）
    
    API:
    POST /api/plans/{id}/export/?export_format=pdf|word|excel
    GET /api/plans/{id}/report/ - 获取 AIGC 生成的报告内容
    """
    permission_classes = [WorkflowAccessPermission, IsConsultantOrAdmin]
    
    def post(self, request, pk):
        """
        导出志愿方案报告
        
        Query Parameters:
        - export_format: 导出格式 (pdf|word|excel)，默认 pdf
        
        Returns:
        - PDF/Word: 文件流下载
        - Excel: 文件流下载
        """
        logger.info("收到导出志愿方案请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'plan_id': pk
        })

        try:
            # 获取方案并检查权限
            plan = Plan.objects.get(pk=pk)
            self.check_object_permissions(request, plan)
            logger.info("成功获取志愿方案并验证权限", extra={
                'plan_id': plan.id,
                'student_id': plan.student.id
            })
        except Plan.DoesNotExist:
            logger.warning("指定的志愿方案不存在", extra={'plan_id': pk})
            return Response({
                'success': False,
                'message': '方案不存在'
            }, status=status.HTTP_404_NOT_FOUND)
        except PermissionDenied:
            logger.warning("用户无权访问该方案", extra={
                'user_id': request.user.id,
                'plan_id': pk
            })
            return Response({
                'success': False,
                'message': '权限不足：只能导出自己学生的方案'
            }, status=status.HTTP_403_FORBIDDEN)
        
        export_format = request.query_params.get('export_format', 'pdf').lower()
        logger.debug("解析导出参数完成", extra={
            'export_format': export_format,
            'supported_formats': ['pdf', 'word', 'excel']
        })

        if export_format == 'pdf':
            return self._export_pdf(plan, request)
        elif export_format == 'word':
            return self._export_word(plan, request)
        elif export_format == 'excel':
            return self._export_excel(plan, request)
        else:
            logger.warning("不支持的导出格式", extra={
                'provided_format': export_format,
                'supported_formats': ['pdf', 'word', 'excel']
            })
            return Response({
                'error': f'不支持的导出格式：{export_format}',
                'supported_formats': ['pdf', 'word', 'excel']
            }, status=status.HTTP_400_BAD_REQUEST)
    
    def get(self, request, pk):
        """
        获取 AIGC 生成的志愿方案解读报告
        
        Query Parameters:
        - report_type: 报告类型 (IN|OP|CO)，默认 IN
          - IN: 方案解读
          - OP: 优化建议
          - CO: 确认话术
        
        Returns:
        - AIGC 生成的个性化报告数据
        """
        logger.info("收到获取AIGC报告请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'plan_id': pk
        })

        try:
            plan = Plan.objects.get(pk=pk)
            self.check_object_permissions(request, plan)
            logger.info("成功获取志愿方案并验证权限", extra={
                'plan_id': plan.id,
                'student_id': plan.student.id
            })
            
        except Plan.DoesNotExist:
            logger.warning("指定的志愿方案不存在", extra={'plan_id': pk})
            return Response({
                'success': False,
                'message': '方案不存在'
            }, status=status.HTTP_404_NOT_FOUND)
        except PermissionDenied:
            logger.warning("用户无权访问该方案", extra={
                'user_id': request.user.id,
                'plan_id': pk
            })
            return Response({
                'success': False,
                'message': '权限不足'
            }, status=status.HTTP_403_FORBIDDEN)
        
        # 获取报告类型参数（兼容旧的 type 参数名）
        report_type = request.query_params.get('report_type', 
                      request.query_params.get('type', 'IN')).upper()
        
        # 验证报告类型
        valid_types = ['IN', 'OP', 'CO']
        if report_type not in valid_types:
            logger.warning("无效的报告类型", extra={
                'provided_type': report_type,
                'valid_types': valid_types
            })
            return Response({
                'success': False,
                'message': f'无效的报告类型，支持的类型：{", ".join(valid_types)}'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        try:
            # 调用 ai_analysis模块的 AIGC 报告生成器
            generator = AIGCReportGenerator()
            logger.debug("准备调用AIGC报告生成器", extra={
                'generator_instance': id(generator),
                'plan_id': plan.id,
                'report_type': report_type
            })
            
            report_data = generator.generate_report(plan, report_type)
            logger.info("AIGC报告生成成功", extra={
                'plan_id': plan.id,
                'report_type': report_type,
                'content_length': len(report_data.get('content', '')),
                'highlights_count': len(report_data.get('highlights', []))
            })
            
            return Response({
                'success': True,
                'data': report_data
            }, status=status.HTTP_200_OK)
            
        except Exception as e:
            logger.exception("AIGC报告生成失败", extra={
                'plan_id': plan.id,
                'report_type': report_type,
                'error_type': type(e).__name__,
                'error_message': str(e)
            })
            return Response({
                'success': False,
                'message': f'报告生成失败：{str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def _get_report_content(self, plan):
        """
        获取报告内容（已对接 AIGC）
        
        优先从 ai_analysis模块获取千问生成的个性化报告
        如果生成失败，降级为模板化文本
        
        Args:
            plan: Plan 对象
        
        Returns:
            dict: {
                'title': str,
                'content': str,
                'highlights': list,
                'suggestions': list
            }
        """
        logger.debug("开始获取报告内容", extra={
            'plan_id': plan.id,
            'fallback_enabled': True
        })

        try:
            # 调用 ai_analysis模块获取 AIGC 报告
            generator = AIGCReportGenerator()
            report_data = generator.generate_report(plan, 'IN')
            logger.info("成功从AIGC服务获取报告内容", extra={
                'plan_id': plan.id,
                'content_length': len(report_data.get('content', ''))
            })
            
            return report_data
            
        except Exception as e:
            logger.warning("AIGC报告生成失败，使用降级方案", exc_info=True, extra={
                'plan_id': plan.id,
                'error_type': type(e).__name__,
                'error_message': str(e)
            })
            # 降级方案：返回模板化文本
            return {
                'title': '志愿方案解读报告',
                'content': self._get_template_report_content(plan),
                'highlights': [],
                'suggestions': []
            }

    def _get_template_report_content(self, plan):
        """
        获取模板化的报告内容（降级方案）
        
        Args:
            plan: Plan 对象
        
        Returns:
            str: 模板化文本
        """
        logger.debug("生成模板化报告内容", extra={
            'plan_id': plan.id,
            'plan_name': plan.name,
            'student_id': plan.student.id
        })

        student = plan.student
        content = plan.content if isinstance(plan.content, dict) else {}
        optimal_plan = content.get('optimal_plan', [])
        success_rate = content.get('success_rate', 0) * 100
        
        template = f"""
        【考生概况】
        {student.name}同学，{student.get_candidate_type_display()}考生，考试类型：{student.get_exam_type_display()}。
        成绩：{student.score or '未填写'}分，位次：{str(student.rank) if student.rank else '未填写'}名。
        
        【方案概况】
        本方案名称：{plan.name}，方案类型：{plan.get_type_display()}。
        方案共包含{len(optimal_plan)}个志愿，整体成功率约为{success_rate:.1f}%。
        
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
            probability = vol.get('probability', 0) * 100
            
            template += f"{i}. {university} - {major}"
            if gradient or probability > 0:
                parts = []
                if gradient:
                    parts.append(gradient)
                if probability > 0:
                    parts.append(f"录取概率{probability:.1f}%")
                template += f"（{', '.join(parts)}）"
            template += "\n"
        
        template += "\n【温馨提示】\n"
        template += "本方案基于历年录取数据和考生偏好智能生成，仅供参考。\n"
        template += "建议结合考生实际情况和最新招生政策进行适当调整。\n"
        
        return template
    
    def _export_pdf(self, plan, request):
        """
        导出 PDF 格式报告（文字部分）
        
        内容包括：
        1. 考生基本信息
        2. 方案基本信息
        3. 方案解读（AIGC 内容）
        4. 重点志愿推荐
        """
        logger.info("开始导出PDF格式报告", extra={
            'plan_id': plan.id,
            'student_name': plan.student.name,
            'request_user': request.user.username
        })

        try:
            from reportlab.lib.pagesizes import A4
            from reportlab.pdfbase import pdfmetrics
            from reportlab.pdfbase.ttfonts import TTFont
            from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
            from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
            from reportlab.lib.units import cm
            from reportlab.lib import colors
            
            # 注册中文字体
            try:
                # Windows 系统字体路径
                pdfmetrics.registerFont(TTFont('SimSun', 'C:\\Windows\\Fonts\\simsun.ttc'))
                font_name = 'SimSun'
                logger.debug("成功注册宋体字体")
            except Exception:
                # 降级方案：使用不支持中文的默认字体
                font_name = 'Helvetica'
                logger.warning("无法注册中文字体，将使用默认字体")

            # 创建响应对象
            response = HttpResponse(content_type='application/pdf')
            response['Content-Disposition'] = f'attachment; filename="志愿方案_{plan.id}_{plan.student.name}.pdf"'
            
            # 构建文档
            doc = SimpleDocTemplate(response, pagesize=A4)
            elements = []
            styles = getSampleStyleSheet()
            
            # 自定义样式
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
            
            # 标题
            elements.append(Paragraph("志愿方案分析报告", title_style))
            elements.append(Spacer(1, 0.5*cm))
            
            # 考生基本信息
            student = plan.student
            elements.append(Paragraph("一、考生基本信息", 
                                    ParagraphStyle('Heading', parent=styles['Heading2'], 
                                                 fontName=font_name, fontSize=14)))
            
            info_data = [
                ['姓名', student.name],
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
            
            # 方案信息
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
            
            # 方案解读（AIGC 内容）
            elements.append(Paragraph("三、方案解读", 
                                    ParagraphStyle('Heading', parent=styles['Heading2'], 
                                                 fontName=font_name, fontSize=14)))
            
            report_data = self._get_report_content(plan)
            elements.append(Paragraph(report_data['content'].replace('\n', '<br/>'), normal_style))
            elements.append(Spacer(1, 0.5*cm))
            
            # 志愿列表（前 5 个）
            content = plan.content if isinstance(plan.content, dict) else {}
            optimal_plan = content.get('optimal_plan', [])
            
            if optimal_plan:
                elements.append(Paragraph("四、重点志愿推荐（前 5 个）", 
                                        ParagraphStyle('Heading', parent=styles['Heading2'], 
                                                     fontName=font_name, fontSize=14)))
                
                vol_data = [['序号', '院校', '专业', '梯度', '概率']]
                for vol in optimal_plan[:5]:
                    vol_data.append([
                        str(vol.get('volunteer_index', '')),
                        vol.get('university_name', ''),
                        vol.get('major_name', ''),
                        vol.get('gradient_label', ''),
                        f"{vol.get('probability', 0)*100:.1f}%"
                    ])
                
                vol_table = Table(vol_data, colWidths=[2*cm, 4*cm, 4*cm, 2*cm, 2*cm])
                vol_table.setStyle(TableStyle([
                    ('FONTNAME', (0, 0), (-1, -1), font_name),
                    ('FONTSIZE', (0, 0), (-1, -1), 10),
                    ('BACKGROUND', (0, 0), (-1, 0), colors.lightgrey),
                    ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
                    ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
                ]))
                elements.append(vol_table)
            
            # 构建 PDF
            doc.build(elements)
            logger.info("PDF报告生成成功", extra={
                'plan_id': plan.id,
                'file_size': len(response.getvalue()) if hasattr(response, 'getvalue') else 'unknown'
            })
            
            return response
            
        except ImportError as e:
            logger.error("缺少reportlab库", exc_info=True)
            return Response({
                'error': f'PDF 导出功能需要安装 reportlab 库：pip install reportlab'
            }, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except Exception as e:
            logger.exception("PDF导出失败", extra={
                'plan_id': plan.id,
                'error_type': type(e).__name__,
                'error_message': str(e)
            })
            return Response({
                'error': f'PDF 导出失败：{str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def _export_word(self, plan, request):
        """
        导出 Word 格式报告（文字部分）
        
        内容包括：
        1. 考生基本信息
        2. 方案基本信息
        3. 方案解读（AIGC 内容）
        4. 重点志愿推荐
        """
        logger.info("开始导出Word格式报告", extra={
            'plan_id': plan.id,
            'student_name': plan.student.name,
            'request_user': request.user.username
        })

        try:
            from docx import Document
            from docx.shared import Pt, Cm
            from docx.enum.text import WD_ALIGN_PARAGRAPH
            from io import BytesIO
            
            # 创建文档
            doc = Document()
            
            # 标题
            heading = doc.add_heading('志愿方案分析报告', level=1)
            heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
            
            # 考生基本信息
            doc.add_heading('一、考生基本信息', level=2)
            student = plan.student
            
            table = doc.add_table(rows=8, cols=2)
            table.style = 'Table Grid'
            
            info_data = [
                ('姓名', student.name),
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
                row[0].text = label
                row[1].text = value
                row[0].paragraphs[0].runs[0].bold = True
            
            # 方案信息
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
                row[0].text = label
                row[1].text = value
                row[0].paragraphs[0].runs[0].bold = True
            
            # 方案解读（AIGC 内容）
            doc.add_heading('三、方案解读', level=2)
            report_data = self._get_report_content(plan)
            doc.add_paragraph(report_data['content'])
            
            # 志愿列表
            content = plan.content if isinstance(plan.content, dict) else {}
            optimal_plan = content.get('optimal_plan', [])
            
            if optimal_plan:
                doc.add_heading('四、重点志愿推荐（前 5 个）', level=3)
                vol_table = doc.add_table(rows=min(6, len(optimal_plan)+1), cols=5)
                vol_table.style = 'Table Grid'
                
                # 表头
                headers = ['序号', '院校', '专业', '梯度', '概率']
                header_row = vol_table.rows[0].cells
                for i, header in enumerate(headers):
                    header_row[i].text = header
                    header_row[i].paragraphs[0].runs[0].bold = True
                
                # 数据
                for i, vol in enumerate(optimal_plan[:5]):
                    row = vol_table.rows[i+1].cells
                    row[0].text = str(vol.get('volunteer_index', i+1))
                    row[1].text = vol.get('university_name', '')
                    row[2].text = vol.get('major_name', '')
                    row[3].text = vol.get('gradient_label', '')
                    row[4].text = f"{vol.get('probability', 0)*100:.1f}%"
            
            # 保存到响应
            buffer = BytesIO()
            doc.save(buffer)
            buffer.seek(0)
            
            response = HttpResponse(buffer.read(), content_type='application/vnd.openxmlformats-officedocument.wordprocessingml.document')
            response['Content-Disposition'] = f'attachment; filename="志愿方案_{plan.id}_{plan.student.name}.docx"'
            logger.info("Word报告生成成功", extra={
                'plan_id': plan.id,
                'file_size': buffer.getbuffer().nbytes
            })
            
            return response
            
        except ImportError as e:
            logger.error("缺少python-docx库", exc_info=True)
            return Response({
                'error': f'Word 导出功能需要安装 python-docx 库：pip install python-docx'
            }, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except Exception as e:
            logger.exception("Word导出失败", extra={
                'plan_id': plan.id,
                'error_type': type(e).__name__,
                'error_message': str(e)
            })
            return Response({
                'error': f'Word 导出失败：{str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def _export_excel(self, plan, request):
        """
        导出 Excel 格式报告（数据部分 - 模拟志愿表）
        
        内容包括：
        1. 考生基本信息
        2. 完整的模拟志愿填报表
        3. 各志愿录取概率
        """
        logger.info("开始导出Excel格式报告", extra={
            'plan_id': plan.id,
            'student_name': plan.student.name,
            'request_user': request.user.username
        })

        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
            from io import BytesIO
            
            # 创建工作簿
            wb = Workbook()
            ws = wb.active
            ws.title = "模拟志愿表"
            
            # 样式设置
            title_font = Font(name='宋体', size=16, bold=True)
            header_font = Font(name='宋体', size=11, bold=True)
            normal_font = Font(name='宋体', size=10)
            center_alignment = Alignment(horizontal='center', vertical='center')
            left_alignment = Alignment(horizontal='left', vertical='center')
            gray_fill = PatternFill(start_color='DDDDDD', end_color='DDDDDD', fill_type='solid')
            thin_border = Border(
                left=Side(style='thin'),
                right=Side(style='thin'),
                top=Side(style='thin'),
                bottom=Side(style='thin')
            )
            
            # 标题
            ws.merge_cells('A1:F1')
            title_cell = ws['A1']
            title_cell.value = f"志愿方案模拟填报表 - {plan.student.name}"
            title_cell.font = title_font
            title_cell.alignment = center_alignment
            
            # 基本信息
            student = plan.student
            basic_info = [
                ['考生姓名:', student.name, '考试类型:', '普通高考' if student.exam_type == 'GK' else '高职分类考试'],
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
            
            # 空行
            ws.row_dimensions[7].height = 10
            
            # 志愿表头
            headers = ['志愿序号', '院校代码', '院校名称', '专业代码', '专业名称', '录取概率']
            for col, header in enumerate(headers, start=1):
                cell = ws.cell(row=8, column=col, value=header)
                cell.font = header_font
                cell.alignment = center_alignment
                cell.fill = gray_fill
                cell.border = thin_border
            
            # 填充志愿数据
            content = plan.content if isinstance(plan.content, dict) else {}
            optimal_plan = content.get('optimal_plan', [])
            
            for row_idx, vol in enumerate(optimal_plan, start=9):
                ws.cell(row=row_idx, column=1, value=vol.get('volunteer_index', row_idx-8)).alignment = center_alignment
                ws.cell(row=row_idx, column=2, value=vol.get('admission_code', '')).alignment = center_alignment
                ws.cell(row=row_idx, column=3, value=vol.get('university_name', '')).alignment = left_alignment
                ws.cell(row=row_idx, column=4, value=vol.get('major_code', '')).alignment = center_alignment
                ws.cell(row=row_idx, column=5, value=vol.get('major_name', '')).alignment = left_alignment
                probability = vol.get('probability', 0)
                ws.cell(row=row_idx, column=6, value=f"{probability*100:.1f}%").alignment = center_alignment
                
                # 设置所有单元格的边框
                for col in range(1, 7):
                    ws.cell(row=row_idx, column=col).border = thin_border
            
            # 调整列宽
            ws.column_dimensions['A'].width = 12
            ws.column_dimensions['B'].width = 15
            ws.column_dimensions['C'].width = 25
            ws.column_dimensions['D'].width = 15
            ws.column_dimensions['E'].width = 25
            ws.column_dimensions['F'].width = 12
            
            # 保存到响应
            buffer = BytesIO()
            wb.save(buffer)
            buffer.seek(0)
            
            response = HttpResponse(buffer.read(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            response['Content-Disposition'] = f'attachment; filename="志愿方案_{plan.id}_{plan.student.name}.xlsx"'
            logger.info("Excel报告生成成功", extra={
                'plan_id': plan.id,
                'file_size': buffer.getbuffer().nbytes,
                'row_count': len(optimal_plan) + 8
            })
            
            return response
            
        except ImportError as e:
            logger.error("缺少openpyxl库", exc_info=True)
            return Response({
                'error': f'Excel导出功能需要安装 openpyxl 库：pip install openpyxl'
            }, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except Exception as e:
            logger.exception("Excel导出失败", extra={
                'plan_id': plan.id,
                'error_type': type(e).__name__,
                'error_message': str(e)
            })
            return Response({
                'error': f'Excel导出失败：{str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)