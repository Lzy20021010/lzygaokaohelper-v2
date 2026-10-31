from io import BytesIO
from django.http import HttpResponse
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from . import BaseWorkflowView
from ..models import Plan, Student
from ..permissions import WorkflowAccessPermission
from ..services.PlanExportService import display_name, export_filename   # M4-6-OC-2：命名复用单点，禁止另起炉灶
import zipfile
import logging

logger = logging.getLogger(__name__)

class BatchExportView(BaseWorkflowView, APIView):
    """
    批量导出方案 API
    
    POST /api/plans/batch-export/
    
    参数:
    - plan_ids: 方案 ID 列表（推荐，精确控制）
    - student_ids: 学生 ID 列表（可选，自动获取每个学生的最终方案）
    - export_format: 导出格式 (pdf|word|excel)，默认 excel；旧名 format 仍兼容
    - is_final_only: 是否仅导出最终方案（当使用 student_ids 时），默认 True
    """
    permission_classes = [WorkflowAccessPermission]
    
    def post(self, request):
        logger.info("收到批量导出请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request)
        })

        plan_ids = request.data.get('plan_ids', [])
        student_ids = request.data.get('student_ids', [])
        # 参数名统一为 export_format（与单方案导出一致）；保留旧名 format 作兼容降级。
        export_format = (request.data.get('export_format')
                         or request.data.get('format')
                         or 'excel').lower()
        is_final_only = request.data.get('is_final_only', True)
        
        logger.debug("解析请求参数完成", extra={
            'has_plan_ids': 'plan_ids' in request.data,
            'plan_ids_count': len(plan_ids),
            'has_student_ids': 'student_ids' in request.data,
            'student_ids_count': len(student_ids),
            'export_format': export_format,
            'is_final_only': is_final_only
        })

        # 检查是否至少提供了一个参数（区分"未提供"和"空列表"）
        has_plan_ids = 'plan_ids' in request.data
        has_student_ids = 'student_ids' in request.data
        
        if not has_plan_ids and not has_student_ids:
            logger.warning("缺少必要参数", extra={'provided_params': list(request.data.keys())})
            return Response({
                'error': '请提供方案 ID 列表或学生 ID 列表'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # 如果提供了 student_ids，转换为 plan_ids
        # 注意：即使 student_ids 是空列表，也会进入这个分支处理
        if has_student_ids and not has_plan_ids:
            logger.debug("通过学生ID列表获取方案", extra={'student_ids_count': len(student_ids)})
            
            # 先验证 student_ids 的权限（咨询师只能访问自己负责的学生）
            if getattr(request.user, 'role', None) == 'CS' and not request.user.is_superuser:
                valid_count = Student.objects.filter(
                    id__in=student_ids,
                    consultant=request.user
                ).count()
                # 如果有部分学生不属于当前咨询师，返回 403
                if valid_count != len(student_ids):
                    logger.warning("咨询师尝试访问非负责学生", extra={
                        'user_id': request.user.id,
                        'total_requested': len(student_ids),
                        'valid_count': valid_count
                    })
                    return Response({
                        'error': '权限不足：只能批量导出自己学生的方案'
                    }, status=status.HTTP_403_FORBIDDEN)
            
            plan_ids = self._get_plan_ids_for_students(
                student_ids, 
                request.user, 
                is_final_only=is_final_only
            )
            
            # 空的学生 ID 列表或没有符合条件的方案 → 404
            if not plan_ids:
                logger.info("未找到符合条件的方案", extra={'student_ids': student_ids})
                return Response({
                    'error': '没有符合条件的方案'
                }, status=status.HTTP_404_NOT_FOUND)
        
        # 先检查方案是否存在（在权限验证之前）
        existing_plan_count = Plan.objects.filter(id__in=plan_ids).count()
        if existing_plan_count == 0:
            logger.info("指定的方案均不存在", extra={'requested_plan_ids': plan_ids})
            return Response({
                'error': '没有符合条件的方案'
            }, status=status.HTTP_404_NOT_FOUND)
        
        # 验证权限并获取方案
        if getattr(request.user, 'role', None) == 'CS' and not request.user.is_superuser:
            plans = Plan.objects.filter(
                id__in=plan_ids, 
                student__consultant=request.user
            ).select_related('student__consultant')
            
            if len(plans) != len(plan_ids):
                logger.warning("咨询师尝试导出非负责学生的方案", extra={
                    'user_id': request.user.id,
                    'requested_count': len(plan_ids),
                    'authorized_count': len(plans)
                })
                return Response({
                    'error': '权限不足：只能批量导出自己学生的方案'
                }, status=status.HTTP_403_FORBIDDEN)
        else:
            plans = Plan.objects.filter(id__in=plan_ids).select_related('student__consultant')
            
        if len(plans) == 0:
            logger.info("未找到符合条件的方案", extra={'plan_ids': plan_ids})
            return Response({
                'error': '没有符合条件的方案'
            }, status=status.HTTP_404_NOT_FOUND)

        logger.info("开始执行批量导出", extra={
            'plan_count': len(plans),
            'export_format': export_format,
            'is_final_only': is_final_only
        })
        
        # 根据格式调用不同的批量导出方法
        if export_format == 'excel':
            return self._batch_export_excel(plans, request)
        elif export_format in ['pdf', 'word']:
            # PDF 和 Word 批量导出打包为 ZIP
            return self._batch_export_archive(plans, request, export_format)
        else:
            logger.warning("不支持的导出格式", extra={
                'format': export_format,
                'supported_formats': ['excel', 'pdf', 'word']
            })
            return Response({
                'error': '不支持的导出格式，仅支持 pdf、word、excel'
            }, status=status.HTTP_400_BAD_REQUEST)
    
    def _get_plan_ids_for_students(self, student_ids, user, is_final_only=True):
        """
        获取学生们的方案 ID 列表
        
        Args:
            student_ids: 学生 ID 列表
            user: 当前用户（用于权限验证）
            is_final_only: 是否仅获取最终方案（默认 True）
        
        Returns:
            plan_ids: 方案 ID 列表
        
        逻辑说明：
        1. 咨询师只能获取自己负责学生的方案
        2. 默认返回每个学生的最终方案（is_final=True）
        3. 如果没有最终方案，返回最新的 AI 方案
        4. 如果没有任何方案，跳过该学生
        """
        logger.debug("开始获取学生对应的方案ID", extra={
            'student_count': len(student_ids),
            'is_final_only': is_final_only,
            'requesting_user_role': getattr(user, 'role', None)
        })

        # 空列表直接返回
        if not student_ids:
            logger.debug("学生ID列表为空")
            return []
        
        # 权限过滤
        queryset = Student.objects.filter(id__in=student_ids)
        if getattr(user, 'role', None) == 'CS' and not user.is_superuser:
            queryset = queryset.filter(consultant=user)
        
        valid_student_ids = list(queryset.values_list('id', flat=True))
        
        if not valid_student_ids:
            logger.info("无有效学生ID", extra={'original_count': len(student_ids)})
            return []
        
        # 优先获取最终方案
        if is_final_only:
            final_plans = Plan.objects.filter(
                student_id__in=valid_student_ids,
                is_final=True
            ).order_by('student_id', '-created_at')
            
            # 每个学生只取一个最终方案（最新的）
            plan_dict = {}
            for plan in final_plans:
                if plan.student_id not in plan_dict:
                    plan_dict[plan.student_id] = plan.id
            
            # 如果有学生没有最终方案，查找他们的 AI 方案
            missing_student_ids = set(valid_student_ids) - set(plan_dict.keys())
            if missing_student_ids:
                ai_plans = Plan.objects.filter(
                    student_id__in=missing_student_ids,
                    type='AI'
                ).order_by('student_id', '-created_at')
                
                for plan in ai_plans:
                    if plan.student_id not in plan_dict:
                        plan_dict[plan.student_id] = plan.id
            
            result = list(plan_dict.values())
            logger.info("成功获取学生对应方案ID", extra={
                'final_plans_count': len(plan_dict),
                'ai_fallback_count': len(result) - len([sid for sid in valid_student_ids if sid in plan_dict]),
                'total_result_count': len(result)
            })
            return result
        else:
            # 获取所有方案（不推荐，数据量可能很大）
            all_plans = Plan.objects.filter(
                student_id__in=valid_student_ids
            ).values_list('id', flat=True)
            
            result = list(all_plans)
            logger.info("获取所有方案ID", extra={
                'student_count': len(valid_student_ids),
                'total_plans_count': len(result)
            })
            return result

    # 批量导出为 Excel（多个 sheet）
    def _batch_export_excel(self, plans, request):
        logger.info("开始批量导出Excel", extra={
            'plan_count': len(plans),
            'sheet_count': len(plans)
        })

        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
            from io import BytesIO
            from ..services.ExportFonts import get_excel_font_name
            excel_font = get_excel_font_name()
            
            wb = Workbook()
            
            # 删除默认 sheet
            default_sheet = wb.active
            wb.remove(default_sheet)
            
            # 为每个方案创建一个 sheet
            for idx, plan in enumerate(plans):
                ws = wb.create_sheet(title=f"方案{idx+1}-{display_name(plan)}")
                
                logger.debug("正在生成方案工作表", extra={
                    'plan_id': plan.id,
                    'student_name': display_name(plan),
                    'worksheet_index': idx + 1
                })

                # 设置样式
                title_font = Font(name=excel_font, size=14, bold=True)
                header_font = Font(name=excel_font, size=10, bold=True)
                normal_font = Font(name=excel_font, size=9)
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
                ws.merge_cells('A1:E1')
                title_cell = ws['A1']
                title_cell.value = f"{plan.name} - {display_name(plan)}"
                title_cell.font = title_font
                title_cell.alignment = center_alignment
                
                # 基本信息
                student = plan.student
                ws.cell(row=3, column=1, value='考试类型:').font = normal_font
                ws.cell(row=3, column=2, value='普通高考' if student.exam_type == 'GK' else '高职分类考试').font = normal_font
                ws.cell(row=3, column=3, value='成绩:').font = normal_font
                ws.cell(row=3, column=4, value=student.score or '未填写').font = normal_font
                ws.cell(row=3, column=5, value='位次:').font = normal_font
                ws.cell(row=4, column=2, value=str(student.rank) if student.rank else '未填写').font = normal_font
                
                # 志愿表头
                headers = ['志愿序号', '院校名称', '专业名称', '梯度']
                for col, header in enumerate(headers, start=1):
                    cell = ws.cell(row=6, column=col, value=header)
                    cell.font = header_font
                    cell.alignment = center_alignment
                    cell.fill = gray_fill
                    cell.border = thin_border
                
                # 填充数据
                content = plan.content if isinstance(plan.content, dict) else {}
                optimal_plan = content.get('optimal_plan', [])
                
                for row_idx, vol in enumerate(optimal_plan, start=7):
                    ws.cell(row=row_idx, column=1, value=vol.get('volunteer_index', row_idx-6)).alignment = center_alignment
                    ws.cell(row=row_idx, column=2, value=vol.get('university_name', '')).alignment = left_alignment
                    ws.cell(row=row_idx, column=3, value=vol.get('major_name', '')).alignment = left_alignment
                    ws.cell(row=row_idx, column=4, value=vol.get('gradient_label', '')).alignment = center_alignment
                    
                    for col in range(1, 5):
                        ws.cell(row=row_idx, column=col).border = thin_border
            
            # 保存
            buffer = BytesIO()
            wb.save(buffer)
            buffer.seek(0)
            
            response = HttpResponse(buffer.read(), content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            response['Content-Disposition'] = 'attachment; filename="批量志愿方案.xlsx"'
            
            logger.info("Excel批量导出完成", extra={
                'plan_count': len(plans),
                'file_size': buffer.getbuffer().nbytes
            })
            
            return response
            
        except ImportError:
            logger.error("缺少openpyxl库", exc_info=True)
            return Response({
                'error': 'Excel导出功能需要安装 openpyxl 库：pip install openpyxl'
            }, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except Exception as e:
            logger.exception("Excel导出失败", extra={
                'error_type': type(e).__name__,
                'error_message': str(e)
            })
            return Response({
                'error': f'Excel导出失败：{str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    # 批量导出为 ZIP 压缩包（PDF 或 Word）
    def _batch_export_archive(self, plans, request, export_format):
        logger.info("开始批量导出归档文件", extra={
            'plan_count': len(plans),
            'archive_format': export_format
        })

        try:
            # 创建 ZIP 文件
            zip_buffer = BytesIO()
            with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
                for plan in plans:
                    # 临时导入 PlanExportView 来复用导出逻辑
                    from .PlanExportView import PlanExportView
                    exporter = PlanExportView()
                    
                    # 根据格式导出
                    if export_format == 'pdf':
                        response = exporter._export_pdf(plan, request)
                        filename = export_filename(plan, 'pdf')
                    else:  # word
                        response = exporter._export_word(plan, request)
                        filename = export_filename(plan, 'word')
                    
                    # 将文件添加到 ZIP
                    if hasattr(response, 'content'):
                        zip_file.writestr(filename, response.content)
                        logger.debug("已添加文件到压缩包", extra={
                            'filename': filename,
                            'size': len(response.content)
                        })
            
            zip_buffer.seek(0)
            
            response = HttpResponse(zip_buffer.read(), content_type='application/zip')
            response['Content-Disposition'] = f'attachment; filename="批量志愿方案_{export_format.upper()}.zip"'
            
            logger.info("归档文件批量导出完成", extra={
                'plan_count': len(plans),
                'archive_format': export_format,
                'file_size': zip_buffer.getbuffer().nbytes
            })
            
            return response
            
        except Exception as e:
            logger.exception("批量导出失败", extra={
                'error_type': type(e).__name__,
                'error_message': str(e)
            })
            return Response({
                'error': f'批量导出失败：{str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)