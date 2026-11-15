from django.contrib.auth import get_user_model
from rest_framework import generics, status
from rest_framework.response import Response
from . import BaseWorkflowView
from ..models import ServiceOrder, Student
from ..serializers.StudentSerializers import StudentSerializer
from ..permissions import WorkflowAccessPermission, IsConsultantOrAdmin
import logging

User = get_user_model()
logger = logging.getLogger(__name__)

class StudentDetailView(BaseWorkflowView, generics.RetrieveUpdateDestroyAPIView):
    """
    GET /api/students/{id}/ - 获取考生详情
    PUT /api/students/{id}/ - 全量更新考生
    PATCH /api/students/{id}/ - 部分更新考生
    DELETE /api/students/{id}/ - 删除考生
    """
    queryset = Student.objects.all()
    serializer_class = StudentSerializer
    permission_classes = [WorkflowAccessPermission, IsConsultantOrAdmin]

    # 基于角色过滤查询集
    def get_queryset(self):
        logger.debug("开始基于角色过滤考生查询集", extra={
            'user_id': self.request.user.id if self.request.user.is_authenticated else None,
            'username': getattr(self.request.user, 'username', None),
            'role': getattr(self.request.user, 'role', None),
            'client_ip': self._get_client_ip(self.request)
        })
        
        user = self.request.user
        
        # 超级管理员可以看到所有考生
        if user.is_superuser or getattr(user, 'role', None) == 'SA':
            logger.debug("超级用户，返回全部相关考生")
            return Student.objects.all()
        
        # 机构管理员（IA）不能看到 SA 带的考生
        if getattr(user, 'role', None) == 'IA':
            # 排除 consultant 为 SA 的考生
            from user_role.models import SystemUser
            sa_users = SystemUser.objects.filter(role='SA').values_list('id', flat=True)
            result = Student.objects.exclude(consultant__in=sa_users)
            logger.debug("机构管理员角色，排除 SA 负责的学生", extra={
                'excluded_sa_count': len(sa_users)
            })
            return result
            
        # 咨询师只能看到自己负责的考生
        if getattr(user, 'role', None) == 'CS':
            result = Student.objects.filter(consultant=user)
            logger.debug("咨询师角色，返回负责学生的考生", extra={'consultant_id': user.id})
            return result
            
        # 其他角色无权访问
        logger.debug("未知角色，无权访问考生")
        return Student.objects.none()
    
    def retrieve(self, request, *args, **kwargs):
        logger.info("收到获取考生详情请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'student_id': kwargs.get('pk')
        })
        
        try:
            instance = self.get_object()
        except Student.DoesNotExist:
            logger.warning("考生不存在或无权访问", extra={
                'user_id': request.user.id,
                'username': getattr(request.user, 'username', None),
                'student_id': kwargs.get('pk')
            })
            return Response({
                'success': False,
                'message': '考生不存在或无权访问'
            }, status=status.HTTP_404_NOT_FOUND)
        
        # 检查权限（咨询师只能查看自己负责的考生）
        if (getattr(request.user, 'role', None) == 'CS' and 
            not request.user.is_superuser and
            instance.consultant != request.user):
            logger.warning("咨询师无权查看其他咨询师负责的考生", extra={
                'user_id': request.user.id,
                'username': getattr(request.user, 'username', None),
                'student_id': instance.id,
                'student_consultant_id': instance.consultant_id
            })
            return Response({
                'success': False,
                'message': '无权查看该考生信息'
            }, status=status.HTTP_403_FORBIDDEN)
        
        # 尝试从缓存获取
        student_data = Student.get_cached(instance.id)
        
        if student_data:
            logger.info("考生详情命中缓存", extra={'student_id': instance.id})
            return Response({
                'success': True,
                'data': student_data,
                'from_cache': True
            })
        
        # 缓存未命中，使用序列化器
        logger.debug("考生详情未命中缓存", extra={'student_id': instance.id})
        serializer = self.get_serializer(instance)
        return Response({
            'success': True,
            'data': serializer.data,
            'from_cache': False
        })

    def update(self, request, *args, **kwargs):
        logger.info("收到更新考生请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'student_id': kwargs.get('pk'),
            'partial_update': kwargs.get('partial', False),  # R15: 日志只读，不消费 kwargs
            'updated_fields': list(request.data.keys()) if request.data else []
        })
        
        try:
            instance = self.get_object()
        except Student.DoesNotExist:
            logger.warning("考生不存在或无权访问", extra={
                'user_id': request.user.id,
                'username': getattr(request.user, 'username', None),
                'student_id': kwargs.get('pk')
            })
            return Response({
                'success': False,
                'message': '考生不存在或无权访问'
            }, status=status.HTTP_404_NOT_FOUND)
        
        partial = kwargs.pop('partial', False)
        
        # 验证咨询师变更权限
        # 同时支持 consultant 和 consultant_id 两种字段名
        consultant_value = request.data.get('consultant') or request.data.get('consultant_id')
        if consultant_value:
            consultant_id = consultant_value
            try:
                consultant = User.objects.get(id=consultant_id)
                
                # 验证不能指派给数据分析师
                if consultant.role == 'AS':
                    logger.warning("尝试将考生指派给数据分析师", extra={
                        'user_id': request.user.id,
                        'username': getattr(request.user, 'username', None),
                        'student_id': instance.id,
                        'attempted_consultant_id': consultant_id,
                        'attempted_consultant_role': consultant.role
                    })
                    return Response({
                        'success': False,
                        'message': '数据分析师不能作为考生的负责咨询师'
                    }, status=status.HTTP_400_BAD_REQUEST)
                
                # 关键修正：咨询师不能将考生指派给其他咨询师
                if (getattr(request.user, 'role', None) == 'CS' and 
                    not request.user.is_superuser):
                    # 咨询师只能将考生指派给自己
                    if consultant != request.user:
                        logger.warning("咨询师尝试将考生指派给其他咨询师", extra={
                            'user_id': request.user.id,
                            'username': getattr(request.user, 'username', None),
                            'student_id': instance.id,
                            'attempted_consultant_id': consultant_id
                        })
                        return Response({
                            'success': False,
                            'message': '咨询师不能将考生指派给其他咨询师'
                        }, status=status.HTTP_403_FORBIDDEN)
                
                # 管理员可以自由指派考生
                elif not (request.user.is_superuser or getattr(request.user, 'role', None) in ['SA', 'IA']):
                    logger.warning("非管理员用户尝试重新指派考生", extra={
                        'user_id': request.user.id,
                        'username': getattr(request.user, 'username', None),
                        'student_id': instance.id,
                        'attempted_consultant_id': consultant_id,
                        'user_role': getattr(request.user, 'role', None)
                    })
                    return Response({
                        'success': False,
                        'message': '只有管理员可以重新指派考生'
                    }, status=status.HTTP_403_FORBIDDEN)
                
                # 更新咨询师
                instance.consultant = consultant
                
            except User.DoesNotExist:
                logger.warning("指定的咨询师不存在", extra={
                    'user_id': request.user.id,
                    'username': getattr(request.user, 'username', None),
                    'student_id': instance.id,
                    'missing_consultant_id': consultant_id
                })
                return Response({
                    'success': False,
                    'message': '指定的咨询师不存在'
                }, status=status.HTTP_400_BAD_REQUEST)
        
        serializer = self.get_serializer(instance, data=request.data, partial=partial)
        if serializer.is_valid():
            self.perform_update(serializer)
            if getattr(instance, '_prefetched_objects_cache', None):
                instance._prefetched_objects_cache = {}
            logger.info("考生信息更新成功", extra={
                'student_id': instance.id,
                'student_name': instance.name,
                'updated_fields': list(request.data.keys()),
                'modified_by': request.user.username,
                'from_cache': False
            })
            return Response({
                'success': True,
                'message': '考生信息更新成功',
                'data': serializer.data
            })
        else:
            logger.warning("考生信息更新失败", extra={
                'student_id': instance.id,
                'student_name': instance.name,
                'errors': serializer.errors,
                'submitted_data': request.data
            })
            return Response({
                'success': False,
                'message': '考生信息更新失败',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

    def destroy(self, request, *args, **kwargs):
        logger.info("收到删除考生请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'student_id': kwargs.get('pk')
        })
        
        try:
            instance = self.get_object()
        except Student.DoesNotExist:
            logger.warning("考生不存在或无权访问", extra={
                'user_id': request.user.id,
                'username': getattr(request.user, 'username', None),
                'student_id': kwargs.get('pk')
            })
            return Response({
                'success': False,
                'message': '考生不存在或无权访问'
            }, status=status.HTTP_404_NOT_FOUND)
            
        student_name = instance.name
        student_id = instance.id
        
        logger.debug("准备删除考生", extra={
            'student_id': student_id,
            'student_name': student_name,
            'consultant_id': instance.consultant_id
        })
        
        self.perform_destroy(instance)
        
        logger.info("考生删除成功", extra={
            'student_id': student_id,
            'student_name': student_name,
            'deleted_by': request.user.username
        })
        
        return Response({
            'success': True,
            'message': f'考生 {student_name} 删除成功'
        }, status=status.HTTP_200_OK)


class StudentProgressView(StudentDetailView):
    """
    GET /api/students/{id}/progress/ - 工作台七段进度所需的派生事实

    只做一件事：告诉前端该考生是否已有付清的服务订单。

    🔴 纯只读派生端点，不写任何业务数据、不产生任何 ORM 实体。
    🔴 继承 StudentDetailView 只为复用其 get_queryset()：
       SA 看全部 / IA 排除 SA 名下 / CS 只见自己负责的考生。
       两条口径必须同源，禁止在本类里另写一套过滤。
    🔴 只返回 is_paid 一个布尔，**不得**返回订单条数、金额、单号、
       支付状态明细——订单功能已对 CS 关闭，此端点不是旁路。
    🔴 不走缓存：付费状态必须实时，workflow 模块 TTL 600 秒会让
       刚补录的支付记录在进度条上滞后 10 分钟。
    """
    http_method_names = ['get']

    def get(self, request, student_pk):
        logger.info("收到获取考生进度请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'student_id': student_pk,
        })

        # 可见性完全由父类的 get_queryset 决定；查不到一律 404，不区分「不存在」与「无权」
        student = self.get_queryset().filter(pk=student_pk).first()
        if student is None:
            logger.warning("考生不存在或无权访问", extra={
                'user_id': request.user.id if request.user.is_authenticated else None,
                'student_id': student_pk,
            })
            return Response({
                'success': False,
                'message': '考生不存在或无权访问',
            }, status=status.HTTP_404_NOT_FOUND)

        is_paid = ServiceOrder.objects.filter(
            student_id=student.pk,
            payment_status='PD',
        ).exists()

        logger.info("考生进度派生完成", extra={
            'student_id': student.pk,
            'is_paid': is_paid,
        })
        return Response({
            'success': True,
            'data': {'is_paid': is_paid},
        })