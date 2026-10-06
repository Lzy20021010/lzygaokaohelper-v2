from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from workflow.models import Student
from .BaseAIAnalysisView import BaseAIAnalysisView
from ..permissions import AIAnalysisAccessPermission, IsConsultantOrAdmin
from ..services.PlanGenerator import HungarianPlanGenerator
import logging

logger = logging.getLogger(__name__)

class PlanReferenceView(BaseAIAnalysisView, APIView):
    """
    志愿参考数据 API
    GET /api/plan-generation/{student_id}/reference/ - 获取所有可参考数据

    功能：为考生筛选所有符合条件的招生专业，并提供完整的参考信息
    """
    permission_classes = [AIAnalysisAccessPermission, IsConsultantOrAdmin]

    def get(self, request, student_id):
        logger.info("收到获取志愿参考数据请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'student_id': student_id
        })

        try:
            student = get_object_or_404(Student, pk=student_id)
            
            # 权限检查
            if not self._check_student_permission(request, student):
                logger.warning("权限不足", extra={
                    'user_id': request.user.id,
                    'student_id': student_id,
                    'attempted_action': 'view_reference_data'
                })
                return Response({
                    'success': False,
                    'message': '权限不足'
                }, status=status.HTTP_403_FORBIDDEN)

            logger.info("权限检查通过，准备生成参考数据", extra={
                'student_id': student_id,
                'user_id': request.user.id
            })

            # 生成参考数据
            generator = HungarianPlanGenerator()
            reference_data = generator.get_all_reference_data(student)
            
            logger.info("参考数据生成完成", extra={
                'student_id': student_id,
                'reference_count': len(reference_data),
                'generator_instance': id(generator)
            })

            if len(reference_data) == 0:
                logger.info("未找到符合条件的招生专业", extra={'student_id': student_id})
                return Response({
                    'success': False,
                    'message': '未找到符合条件的招生专业'
                }, status=status.HTTP_404_NOT_FOUND)

            logger.info("成功返回参考数据", extra={
                'student_id': student_id,
                'total_count': len(reference_data)
            })
            
            return Response({
                'success': True,
                'data': {
                    'student_id': student.id,
                    'student_name': student.name,
                    'exam_type': student.exam_type,
                    'exam_type_display': student.get_exam_type_display(),
                    'total_count': len(reference_data),
                    'reference_list': reference_data
                }
            }, status=status.HTTP_200_OK)

        except Exception as e:
            logger.exception("获取参考数据时发生未预期异常", extra={
                'student_id': student_id,
                'error_type': type(e).__name__,
                'error_message': str(e)
            })
            return Response({
                'success': False,
                'message': f'获取参考数据失败：{str(e)}'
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