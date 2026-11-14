from django.http import HttpResponse
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied
from ai_analysis.services.ReportGenerator import AIGCReportGenerator
from . import BaseWorkflowView
from ..models import Plan
from ..permissions import WorkflowAccessPermission, IsConsultantOrAdmin
from ..services import PlanExportService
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
            response = self._export_pdf(plan, request)
        elif export_format == 'word':
            response = self._export_word(plan, request)
        elif export_format == 'excel':
            response = self._export_excel(plan, request)
        else:
            logger.warning("不支持的导出格式", extra={
                'provided_format': export_format,
                'supported_formats': ['pdf', 'word', 'excel']
            })
            return Response({
                'error': f'不支持的导出格式：{export_format}',
                'supported_formats': ['pdf', 'word', 'excel']
            }, status=status.HTTP_400_BAD_REQUEST)

        # T45b：导出已被标记的终稿成功 ⇒ 记一次导出痕迹（阶段条据此派生「交付」）
        if plan.is_final and getattr(response, 'status_code', None) == 200:
            from django.utils import timezone
            Plan.objects.filter(pk=plan.pk).update(last_exported_at=timezone.now())
        return response
    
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
        获取报告内容（M4-6：渲染逻辑已迁至 workflow/services/PlanExportService.py，
        方法名保留——批量导出与既有测试可能引用；行为不变，仅转发）。
        """
        return PlanExportService.get_report_content(plan)

    def _get_template_report_content(self, plan):
        """模板化报告内容（M4-6：转发服务层，行为不变）"""
        return PlanExportService.get_template_report_content(plan)

    def _export_pdf(self, plan, request):
        """
        导出 PDF 格式报告（文字部分）——M4-6 委派服务层 render，行为零变更
        """
        logger.info("开始导出PDF格式报告", extra={
            'plan_id': plan.id,
            'student_name': plan.student.name,
            'request_user': request.user.username
        })

        try:
            built = PlanExportService.build_export(plan, 'pdf')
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

        data = built['bytes']
        response = HttpResponse(data, content_type=built['content_type'])
        response['Content-Disposition'] = f'attachment; filename="{built["filename"]}"'
        logger.info("PDF报告生成成功", extra={
            'plan_id': plan.id,
            'file_size': built['size_bytes']
        })
        return response

    def _export_word(self, plan, request):
        """
        导出 Word 格式报告（文字部分）——M4-6 委派服务层 render，行为零变更
        """
        logger.info("开始导出Word格式报告", extra={
            'plan_id': plan.id,
            'student_name': plan.student.name,
            'request_user': request.user.username
        })

        try:
            built = PlanExportService.build_export(plan, 'word')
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

        data = built['bytes']
        response = HttpResponse(data, content_type=built['content_type'])
        response['Content-Disposition'] = f'attachment; filename="{built["filename"]}"'
        logger.info("Word报告生成成功", extra={
            'plan_id': plan.id,
            'file_size': built['size_bytes']
        })
        return response

    def _export_excel(self, plan, request):
        """
        导出 Excel 格式报告（数据部分 - 模拟志愿表）——M4-6 委派服务层 render，行为零变更
        """
        logger.info("开始导出Excel格式报告", extra={
            'plan_id': plan.id,
            'student_name': plan.student.name,
            'request_user': request.user.username
        })

        try:
            built = PlanExportService.build_export(plan, 'excel')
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

        data = built['bytes']
        content = plan.content if isinstance(plan.content, dict) else {}
        optimal_plan = content.get('optimal_plan', [])
        response = HttpResponse(data, content_type=built['content_type'])
        response['Content-Disposition'] = f'attachment; filename="{built["filename"]}"'
        logger.info("Excel报告生成成功", extra={
            'plan_id': plan.id,
            'file_size': built['size_bytes'],
            'row_count': len(optimal_plan) + 8
        })
        return response
