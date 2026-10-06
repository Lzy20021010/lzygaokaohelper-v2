from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied
from . import BaseWorkflowView
from ..models import Student, ServiceProgress
from ..serializers.ProgressSerializers import ServiceProgressSerializer
from ..permissions import WorkflowAccessPermission, IsConsultantOrAdmin
import logging

logger = logging.getLogger(__name__)

class ServiceProgressView(BaseWorkflowView, APIView):
    """
    GET /api/students/{id}/progress/ - 获取进度
    POST /api/students/{id}/progress/ - 创建进度记录
    PUT /api/students/{id}/progress/ - 更新进度
    """
    permission_classes = [WorkflowAccessPermission, IsConsultantOrAdmin]
    
    def get(self, request, student_pk):
        logger.info("收到获取服务进度请求", extra={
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
            logger.info("成功验证学生对象权限", extra={
                'student_id': student.id,
                'user_id': request.user.id
            })
            
        except Student.DoesNotExist:
            logger.warning("考生不存在", extra={'student_id': student_pk})
            return Response({
                'success': False,
                'message': '考生不存在'
            }, status=status.HTTP_404_NOT_FOUND)
        except PermissionDenied:
            logger.warning("用户无权访问该学生进度", extra={
                'user_id': request.user.id,
                'student_id': student_pk
            })
            return Response({
                'success': False,
                'message': '权限不足：只能查看自己负责的学生进度'
            }, status=status.HTTP_403_FORBIDDEN)
        
        # 尝试从缓存获取
        progress_data = ServiceProgress.get_by_student_cached(student.id)
        
        if progress_data:
            logger.info("服务进度数据命中缓存", extra={'student_id': student.id})
            return Response({
                'success': True,
                'data': progress_data,
                'from_cache': True
            })
        
        # 缓存未命中，从数据库查询
        try:
            progress = student.progress
            serializer = ServiceProgressSerializer(progress)
            logger.info("从数据库获取服务进度成功", extra={'student_id': student.id})
            return Response({
                'success': True,
                'data': serializer.data,
                'from_cache': False
            })
        except ServiceProgress.DoesNotExist:
            logger.info("该学生尚未创建服务进度记录", extra={'student_id': student.id})
            return Response({
                'success': False,
                'message': '进度记录不存在'
            }, status=status.HTTP_404_NOT_FOUND)
    
    def post(self, request, student_pk):
        logger.info("收到创建服务进度请求", extra={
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
            logger.info("成功验证学生对象权限", extra={
                'student_id': student.id,
                'user_id': request.user.id
            })
            
        except Student.DoesNotExist:
            logger.warning("考生不存在", extra={'student_id': student_pk})
            return Response({
                'success': False,
                'message': '考生不存在'
            }, status=status.HTTP_404_NOT_FOUND)
        except PermissionDenied:
            logger.warning("用户无权为该学生创建进度记录", extra={
                'user_id': request.user.id,
                'student_id': student_pk
            })
            return Response({
                'success': False,
                'message': '权限不足：只能为自己的学生创建进度记录'
            }, status=status.HTTP_403_FORBIDDEN)
        
        # 检查是否已存在进度记录
        if hasattr(student, 'progress'):
            logger.warning("尝试重复创建服务进度记录", extra={'student_id': student.id})
            return Response({
                'success': False,
                'message': '进度记录已存在，请使用PUT方法更新'
            }, status=status.HTTP_400_BAD_REQUEST)
        
        # 准备进度数据，明确包含student字段
        progress_data = request.data.copy()
        progress_data['student'] = student.id
        
        serializer = ServiceProgressSerializer(data=progress_data)
        if serializer.is_valid():
            progress = serializer.save()
            logger.info("服务进度记录创建成功", extra={
                'progress_id': progress.id,
                'student_id': student.id,
                'created_by': request.user.username
            })
            return Response({
                'success': True,
                'message': '进度记录创建成功',
                'data': ServiceProgressSerializer(progress).data
            }, status=status.HTTP_201_CREATED)
        else:
            logger.warning("服务进度数据验证失败", extra={
                'student_id': student_pk,
                'errors': serializer.errors,
                'submitted_data': request.data
            })
            return Response({
                'success': False,
                'message': '进度记录创建失败',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)
    
    def put(self, request, student_pk):
        logger.info("收到更新服务进度请求", extra={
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
            logger.info("成功验证学生对象权限", extra={
                'student_id': student.id,
                'user_id': request.user.id
            })
            
        except Student.DoesNotExist:
            logger.warning("考生不存在", extra={'student_id': student_pk})
            return Response({
                'success': False,
                'message': '考生不存在'
            }, status=status.HTTP_404_NOT_FOUND)
        except PermissionDenied:
            logger.warning("用户无权更新该学生进度", extra={
                'user_id': request.user.id,
                'student_id': student_pk
            })
            return Response({
                'success': False,
                'message': '权限不足：只能更新自己负责的学生进度'
            }, status=status.HTTP_403_FORBIDDEN)
        
        try:
            progress = student.progress
            
            # 准备更新数据
            update_data = request.data.copy()
            # 明确设置student字段（虽然不应该被更新，但确保完整性）
            update_data['student'] = student.id
            
            serializer = ServiceProgressSerializer(progress, data=update_data, partial=True)
            if serializer.is_valid():
                serializer.save()
                logger.info("服务进度记录更新成功", extra={
                    'progress_id': progress.id,
                    'student_id': student.id,
                    'updated_by': request.user.username,
                    'updated_fields': list(request.data.keys())
                })
                return Response({
                    'success': True,
                    'message': '进度记录更新成功',
                    'data': serializer.data
                })
            else:
                logger.warning("服务进度数据更新验证失败", extra={
                    'progress_id': progress.id,
                    'student_id': student.id,
                    'errors': serializer.errors,
                    'submitted_data': request.data
                })
                return Response({
                    'success': False,
                    'message': '进度记录更新失败',
                    'errors': serializer.errors
                }, status=status.HTTP_400_BAD_REQUEST)
        except ServiceProgress.DoesNotExist:
            logger.warning("尝试更新不存在的服务进度记录", extra={'student_id': student_pk})
            return Response({
                'success': False,
                'message': '进度记录不存在，请先创建'
            }, status=status.HTTP_404_NOT_FOUND)