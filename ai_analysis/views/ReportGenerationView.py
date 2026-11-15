from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from workflow.models import Plan
from .BaseAIAnalysisView import BaseAIAnalysisView
from ..permissions import AIAnalysisAccessPermission, IsConsultantOrAdmin
from ..services.ReportGenerator import AIGCReportGenerator
from ..serializers.ReportSerializer import ReportGenerationRequestSerializer
import logging

logger = logging.getLogger(__name__)

class ReportGenerationView(BaseAIAnalysisView, APIView):
    """
    AIGC 志愿方案报告生成视图

    POST /api/report-generation/{plan_id}/ - 生成或获取报告
    GET  /api/report-generation/{plan_id}/ - 获取已有报告

    Query Parameters (GET):
    - report_type: 报告类型 (IN|OP|CO)
                  默认：IN
                  - IN: 方案解读
                  - OP: 优化建议
                  - CO: 确认话术

    Request Body (POST):
    {
        "report_type": "IN"  // 可选，默认 IN
    }

    权限要求：
    - 必须是咨询师或管理员
    - 必须有权限访问该学生的分析数据
    """
    permission_classes = [AIAnalysisAccessPermission, IsConsultantOrAdmin]

    def get(self, request, plan_id):
        """
        获取 AIGC 生成的志愿方案解读报告

        如果报告已存在，直接返回；否则实时生成
        """
        logger.info("收到获取AIGC报告请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'plan_id': plan_id,
            'method': 'GET'
        })

        try:
            plan = Plan.objects.get(pk=plan_id)

            # 权限检查
            self.check_object_permissions(request, plan)
            logger.info("权限检查通过", extra={
                'user_id': request.user.id,
                'plan_id': plan_id,
                'student_id': plan.student.id
            })

        except Plan.DoesNotExist:
            logger.warning("志愿方案不存在", extra={'plan_id': plan_id})
            return Response({
                'success': False,
                'message': '方案不存在'
            }, status=status.HTTP_404_NOT_FOUND)

        # 获取报告类型参数
        report_type = request.query_params.get('report_type', 'IN')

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
            # 调用 AIGC 报告生成器
            generator = AIGCReportGenerator()
            logger.debug("开始生成AIGC报告", extra={
                'plan_id': plan_id,
                'report_type': report_type,
                'generator_instance': id(generator)
            })

            report_data = generator.generate_report(plan, report_type)

            logger.info("成功获取AIGC报告", extra={
                'plan_id': plan_id,
                'report_type': report_type,
                'content_length': len(report_data.get('content', '')),
                'highlights_count': len(report_data.get('highlights', []))
            })

            # 返回成功响应
            return Response({
                'success': True,
                'data': report_data
            }, status=status.HTTP_200_OK)

        except Exception as e:
            logger.exception("获取AIGC报告时发生未预期异常", extra={
                'plan_id': plan_id,
                'report_type': report_type,
                'error_type': type(e).__name__,
                'error_message': str(e)
            })
            return Response({
                'success': False,
                'message': f'报告生成失败：{str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)

    def post(self, request, plan_id):
        """
        生成或重新生成 AIGC 报告

        即使报告已存在，也会强制重新生成（消耗 Token）
        """
        logger.info("收到重新生成AIGC报告请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'plan_id': plan_id,
            'method': 'POST'
        })

        try:
            plan = Plan.objects.get(pk=plan_id)

            # 权限检查
            self.check_object_permissions(request, plan)
            logger.info("权限检查通过", extra={
                'user_id': request.user.id,
                'plan_id': plan_id,
                'student_id': plan.student.id
            })

        except Plan.DoesNotExist:
            logger.warning("志愿方案不存在", extra={'plan_id': plan_id})
            return Response({
                'success': False,
                'message': '方案不存在'
            }, status=status.HTTP_404_NOT_FOUND)

        # 验证请求参数
        serializer = ReportGenerationRequestSerializer(data=request.data)
        if not serializer.is_valid():
            logger.warning("请求参数验证失败", extra={
                'errors': serializer.errors,
                'request_data': request.data
            })
            return Response({
                'success': False,
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

        report_type = serializer.validated_data.get('report_type', 'interpretation')
        logger.debug("已获取有效请求参数", extra={
            'report_type': report_type
        })

        try:
            # 强制重新生成报告（不检查缓存）
            generator = AIGCReportGenerator()
            
            # 先清除 Redis 缓存（确保真正重新生成）
            from common.utils.CacheManager import CacheManager
            import hashlib
            cache_key_string = f"plan:{plan.id}:report:{report_type}"
            cache_key_hash = hashlib.md5(cache_key_string.encode('utf-8')).hexdigest()
            _report_rev = CacheManager.get_revision(f'p{plan.id}')
            full_cache_key = CacheManager.get_key(
                'ai_analysis', 'report', f'gen:p{plan.id}:r{_report_rev}:{cache_key_hash}')
            CacheManager.delete(full_cache_key)
            logger.debug("已清除旧报告缓存", extra={'cache_key': full_cache_key})

            # 先删除旧的记录（如果需要重新生成）
            from ..models import AnalysisRequest
            deleted_count = AnalysisRequest.objects.filter(
                student=plan.student,
                request_type='RP',
                input_data__plan_id=plan.id,
                input_data__report_type=report_type
            ).delete()[0]
            logger.debug("已删除旧分析请求记录", extra={'deleted_count': deleted_count})

            # 生成新报告
            report_data = generator.generate_report(plan, report_type)
            logger.info("AIGC报告重新生成完成", extra={
                'plan_id': plan_id,
                'report_type': report_type,
                'content_length': len(report_data.get('content', '')),
                'highlights_count': len(report_data.get('highlights', []))
            })

            return Response({
                'success': True,
                'data': report_data,
                'message': '报告已重新生成'
            }, status=status.HTTP_201_CREATED)

        except Exception as e:
            logger.exception("重新生成AIGC报告时发生未预期异常", extra={
                'plan_id': plan_id,
                'report_type': report_type,
                'error_type': type(e).__name__,
                'error_message': str(e)
            })
            return Response({
                'success': False,
                'message': f'报告生成失败：{str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)