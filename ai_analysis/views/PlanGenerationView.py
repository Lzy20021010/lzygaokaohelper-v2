from django.utils import timezone
from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from workflow.models import Student
from ai_analysis.models import AnalysisRequest
from .BaseAIAnalysisView import BaseAIAnalysisView
from ..permissions import AIAnalysisAccessPermission, IsConsultantOrAdmin
from ..services.PlanGenerator import HungarianPlanGenerator
from ..serializers.PlanGenerationSerializer import PlanGenerationRequestSerializer
import logging

logger = logging.getLogger(__name__)

class PlanGenerationView(BaseAIAnalysisView, APIView):
    """
    志愿方案生成API
    POST /api/plan-generation/ - 生成最优志愿方案
    GET /api/plan-generation/{student_id}/reference/ - 获取所有可参考数据
    """
    permission_classes = [AIAnalysisAccessPermission, IsConsultantOrAdmin]
    
    def post(self, request):
        """
        生成志愿方案
        输入：{
            "student_id": 1
        }
        """
        logger.info("收到志愿方案生成请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request)
        })

        # 使用序列化器验证请求数据
        serializer = PlanGenerationRequestSerializer(data=request.data)
        if not serializer.is_valid():
            # 提取第一个错误消息
            errors = serializer.errors
            error_message = '参数验证失败'
            if errors:
                # 获取第一个字段的第一个错误
                for field_errors in errors.values():
                    if field_errors and isinstance(field_errors, list):
                        error_message = field_errors[0]
                        break
            
            logger.warning("请求参数验证失败", extra={
                'errors': errors,
                'request_data': request.data
            })
            return Response({
                'success': False,
                'message': error_message,
                'errors': errors
            }, status=status.HTTP_400_BAD_REQUEST)
        
        student_id = serializer.validated_data['student_id']
        # W15：风险偏好已从请求契约移除，方案生成恒用稳健档
        risk_preference = 'balanced'
        
        logger.debug("开始处理方案生成", extra={
            'student_id': student_id,
            'risk_preference': risk_preference
        })

        try:
            student = get_object_or_404(Student, pk=student_id)
            
            # 权限检查
            if not self._check_student_permission(request, student):
                logger.warning("权限不足", extra={
                    'user_id': request.user.id,
                    'student_id': student_id,
                    'attempted_action': 'generate_plan'
                })
                return Response({
                    'success': False,
                    'message': '权限不足：只能访问负责学生的方案'
                }, status=status.HTTP_403_FORBIDDEN)
            
            logger.info("权限检查通过，准备生成志愿方案", extra={
                'student_id': student_id,
                'user_id': request.user.id
            })

            # 调用算法生成方案
            generator = HungarianPlanGenerator()
            result = generator.generate_optimal_plan(student, risk_preference)
            
            logger.info("志愿方案生成完成", extra={
                'student_id': student_id,
                'risk_preference': risk_preference,
                'optimal_plan_count': len(result.get('optimal_plan', [])),
                'gradient_distribution': result.get('gradient_distribution')
            })
            
            # 添加生成时间
            result['generated_at'] = timezone.now().isoformat()
            
            # 记录分析日志
            self._log_analysis_request(student, result, risk_preference)
            logger.debug("分析请求日志记录完成", extra={'student_id': student_id})
            
            return Response({
                'success': True,
                'message': '志愿方案生成完成',
                'data': result,
            }, status=status.HTTP_200_OK)
            
        except ValueError as e:
            logger.warning("参数错误", extra={
                'student_id': student_id,
                'error_message': str(e)
            })
            return Response({
                'success': False,
                'message': f'参数错误：{str(e)}'
            }, status=status.HTTP_400_BAD_REQUEST)
        except Exception as e:
            logger.exception("方案生成过程发生未预期异常", extra={
                'student_id': student_id,
                'error_type': type(e).__name__,
                'error_message': str(e)
            })
            return Response({
                'success': False,
                'message': f'方案生成失败：{str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    def _check_student_permission(self, request, student):
        user = request.user
        
        logger.debug("执行学生对象权限检查", extra={
            'user_id': user.id,
            'user_role': getattr(user, 'role', None),
            'student_id': student.id,
            'student_consultant': getattr(student.consultant, 'id', None) if student.consultant else None
        })
        
        if user.is_superuser or getattr(user, 'role', None) in ['SA', 'IA']:
            logger.debug("超级用户或管理员，权限检查通过")
            return True
        if getattr(user, 'role', None) == 'CS':
            has_access = student.consultant == user
            logger.debug("咨询师角色权限检查结果", extra={
                'consultant_id': user.id,
                'expected_consultant': getattr(student.consultant, 'id', None),
                'access_granted': has_access
            })
            return has_access
        logger.debug("未知角色，拒绝访问")
        return False

    # 记录分析请求日志
    def _log_analysis_request(self, student, result, risk_preference):
        try:
            AnalysisRequest.objects.create(
                student=student,
                raw_text=f"AI 志愿方案生成 - {risk_preference}",
                request_type='PA',
                input_data={
                    'risk_preference': risk_preference,
                    'exam_type': student.exam_type,
                    'has_rank': bool(student.rank),
                },
                result_data=result,
                status='CL',
                completed_at=timezone.now()
            )
            logger.info("分析请求日志记录成功", extra={
                'student_id': student.id,
                'risk_preference': risk_preference
            })
        except Exception as e:
            logger.error("分析请求日志记录失败", exc_info=True, extra={
                'student_id': student.id,
                'error_type': type(e).__name__
            })
            pass