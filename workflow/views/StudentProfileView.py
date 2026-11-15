from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied
from . import BaseWorkflowView
from ..models import Student, StudentProfile
from ..serializers.ProfileSerializers import StudentProfileSerializer
from ..permissions import WorkflowAccessPermission, IsConsultantOrAdmin
import logging
from common.utils.CacheManager import CacheManager

logger = logging.getLogger(__name__)

class StudentProfileView(BaseWorkflowView, APIView):
    """
    GET /api/students/{id}/profile/ - 获取档案
    POST /api/students/{id}/profile/ - 创建/更新档案
    PUT /api/students/{id}/profile/ - 更新档案
    """
    permission_classes = [WorkflowAccessPermission, IsConsultantOrAdmin]

    # 获取考生档案
    def get(self, request, student_pk):
        logger.info("收到获取考生档案请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'student_id': student_pk
        })
        
        # 先检查权限，再获取对象
        try:
            # 尝试获取学生并检查权限
            student = Student.objects.get(pk=student_pk)
            
            # 手动执行对象权限检查
            self.check_object_permissions(request, student)
            
        except Student.DoesNotExist:
            logger.warning("尝试访问不存在的考生", extra={
                'user_id': request.user.id,
                'username': getattr(request.user, 'username', None),
                'missing_student_id': student_pk
            })
            return Response({
                'success': False,
                'message': '考生不存在'
            }, status=status.HTTP_404_NOT_FOUND)
        except PermissionDenied:
            logger.warning("用户无权访问考生档案", extra={
                'user_id': request.user.id,
                'username': getattr(request.user, 'username', None),
                'student_id': student_pk
            })
            return Response({
                'success': False,
                'message': '权限不足：无权访问该考生档案'
            }, status=status.HTTP_403_FORBIDDEN)
        
        # 尝试从缓存获取
        profile_data = StudentProfile.get_by_student_cached(student.id)
        
        if profile_data:
            logger.info("考生档案命中缓存", extra={'student_id': student_pk})
            return Response({
                'success': True,
                'data': profile_data,
                'from_cache': True
            })
        
        # 缓存未命中，从数据库查询
        try:
            profile = student.profile
            logger.debug("考生档案未命中缓存", extra={'student_id': student_pk})
            serializer = StudentProfileSerializer(profile)
            return Response({
                'success': True,
                'data': serializer.data,
                'from_cache': False
            })
        except StudentProfile.DoesNotExist:
            logger.warning("考生档案记录不存在", extra={'student_id': student_pk})
            return Response({
                'success': False,
                'message': '档案记录不存在'
            }, status=status.HTTP_404_NOT_FOUND)

    # 创建考生档案
    def post(self, request, student_pk):
        logger.info("收到创建考生档案请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'student_id': student_pk,
            'provided_fields': list(request.data.keys())
        })
        
        # 先检查权限，再获取对象
        try:
            # 尝试获取学生并检查权限
            student = Student.objects.get(pk=student_pk)
            
            # 手动执行对象权限检查
            self.check_object_permissions(request, student)
            
        except Student.DoesNotExist:
            logger.warning("尝试为不存在的考生创建档案", extra={
                'user_id': request.user.id,
                'username': getattr(request.user, 'username', None),
                'missing_student_id': student_pk
            })
            return Response({
                'success': False,
                'message': '考生不存在'
            }, status=status.HTTP_404_NOT_FOUND)
        except PermissionDenied:
            logger.warning("用户无权创建考生档案", extra={
                'user_id': request.user.id,
                'username': getattr(request.user, 'username', None),
                'student_id': student_pk
            })
            return Response({
                'success': False,
                'message': '权限不足：只能为自己负责的考生创建档案'
            }, status=status.HTTP_403_FORBIDDEN)
        
        # 检查档案是否已存在
        if hasattr(student, 'profile'):
            logger.warning("尝试为已有档案的考生创建档案", extra={
                'user_id': request.user.id,
                'username': getattr(request.user, 'username', None),
                'student_id': student_pk
            })
            return Response({
                'success': False,
                'message': '档案已存在，请使用PUT方法更新'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # 准备档案数据
        profile_data = request.data.copy()
        profile_data['student'] = student.id
        
        serializer = StudentProfileSerializer(data=profile_data)
        if serializer.is_valid():
            try:
                profile = serializer.save()
                logger.info("考生档案创建成功", extra={
                    'profile_id': profile.id,
                    'student_id': student_pk,
                    'created_by': request.user.username
                })
                return Response({
                    'success': True,
                    'message': '考生档案创建成功',
                    'data': StudentProfileSerializer(profile).data
                }, status=status.HTTP_201_CREATED)
            except Exception as e:
                logger.error("考生档案创建失败", extra={
                    'user_id': request.user.id,
                    'username': getattr(request.user, 'username', None),
                    'student_id': student_pk,
                    'error_message': str(e)
                })
                return Response({
                    'success': False,
                    'message': f'档案创建失败: {str(e)}'
                }, status=status.HTTP_400_BAD_REQUEST)
        else:
            logger.warning("考生档案创建验证失败", extra={
                'user_id': request.user.id,
                'username': getattr(request.user, 'username', None),
                'student_id': student_pk,
                'errors': serializer.errors,
                'submitted_data': request.data
            })
            return Response({
                'success': False,
                'message': '考生档案创建失败',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

    # 更新考生档案
    def put(self, request, student_pk):
        logger.info("收到更新考生档案请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'student_id': student_pk,
            'updated_fields': list(request.data.keys()) if request.data else []
        })
        
        # 先检查权限，再获取对象
        try:
            # 尝试获取学生并检查权限
            student = Student.objects.get(pk=student_pk)
            
            # 手动执行对象权限检查
            self.check_object_permissions(request, student)
            
        except Student.DoesNotExist:
            logger.warning("尝试更新不存在的考生档案", extra={
                'user_id': request.user.id,
                'username': getattr(request.user, 'username', None),
                'missing_student_id': student_pk
            })
            return Response({
                'success': False,
                'message': '考生不存在'
            }, status=status.HTTP_404_NOT_FOUND)
        except PermissionDenied:
            logger.warning("用户无权更新考生档案", extra={
                'user_id': request.user.id,
                'username': getattr(request.user, 'username', None),
                'student_id': student_pk
            })
            return Response({
                'success': False,
                'message': '权限不足：只能更新自己负责的考生档案'
            }, status=status.HTTP_403_FORBIDDEN)
        
        try:
            profile = student.profile
            
            # 创建不包含student字段的数据
            update_data = {}
            # 只复制需要更新的字段
            allowed_fields = ['raw_demand', 'preferences', 'geo_recommendations', 'notes']
            for field in allowed_fields:
                if field in request.data:
                    update_data[field] = request.data[field]
            
            serializer = StudentProfileSerializer(profile, data=update_data, partial=True)
            if serializer.is_valid():
                serializer.save()

                # 需求内容或原始需求文本发生保存动作后，对应结果缓存立即失效；
                # 按请求字段判定，不做内容 diff，同值重存同样失效。
                if 'preferences' in update_data:
                    CacheManager.invalidate_plan_cache(student_pk, 'profile_preferences_save')
                if 'raw_demand' in update_data:
                    CacheManager.invalidate_demand_cache(student_pk, 'profile_raw_demand_save')
                logger.info("考生档案更新成功", extra={
                    'profile_id': profile.id,
                    'student_id': student_pk,
                    'updated_fields': list(update_data.keys()),
                    'modified_by': request.user.username
                })
                return Response({
                    'success': True,
                    'message': '考生档案更新成功',
                    'data': serializer.data
                })
            else:
                logger.warning("考生档案更新验证失败", extra={
                    'profile_id': profile.id,
                    'student_id': student_pk,
                    'errors': serializer.errors,
                    'submitted_data': update_data
                })
                return Response({
                    'success': False,
                    'message': '考生档案更新失败',
                    'errors': serializer.errors
                }, status=status.HTTP_400_BAD_REQUEST)
        except StudentProfile.DoesNotExist:
            logger.warning("尝试更新不存在的考生档案", extra={
                'user_id': request.user.id,
                'username': getattr(request.user, 'username', None),
                'student_id': student_pk
            })
            return Response({
                'success': False,
                'message': '档案不存在，请先创建'
            }, status=status.HTTP_404_NOT_FOUND)