from django.contrib.auth import get_user_model
from rest_framework import generics, status
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from . import BaseWorkflowView
from ..models import Student
from ..serializers.StudentSerializers import StudentListSerializer, StudentSerializer
from ..permissions import WorkflowAccessPermission, IsConsultantOrAdmin
import logging

User = get_user_model()
logger = logging.getLogger(__name__)

class StudentListView(BaseWorkflowView, generics.ListCreateAPIView):
    """
    GET /api/students/ - 获取考生列表（支持过滤、搜索）
    POST /api/students/ - 创建考生
    """
    serializer_class = StudentListSerializer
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
        queryset = Student.objects.all()
        
        # 超级管理员可以看到所有考生
        if user.is_superuser or getattr(user, 'role', None) == 'SA':
            logger.debug("超级用户，返回全部相关考生")
            return queryset
        
        # 机构管理员（IA）不能看到 SA 带的考生
        if getattr(user, 'role', None) == 'IA':
            # 排除 consultant 为 SA 的考生
            from user_role.models import SystemUser
            sa_users = SystemUser.objects.filter(role='SA').values_list('id', flat=True)
            result = queryset.exclude(consultant__in=sa_users)
            logger.debug("机构管理员角色，排除 SA 负责的学生", extra={
                'excluded_sa_count': len(sa_users)
            })
            return result
            
        # 咨询师只能看到自己负责的考生
        if getattr(user, 'role', None) == 'CS':
            result = queryset.filter(consultant=user)
            logger.debug("咨询师角色，返回负责学生的考生", extra={'consultant_id': user.id})
            return result
            
        logger.debug("未知角色，无权访问考生")
        return queryset.none()

    # 获取考生列表（支持过滤、搜索、排序）
    def list(self, request, *args, **kwargs):
        logger.info("收到获取考生列表请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'filters': {
                'exam_type': request.query_params.get('exam_type'),
                'candidate_type': request.query_params.get('candidate_type'),
                'consultant_id': request.query_params.get('consultant_id'),
                'search': request.query_params.get('search'),
                'ordering': request.query_params.get('ordering')
            }
        })
        
        # 获取查询参数
        filters = {}
        search = request.query_params.get('search')
        ordering = request.query_params.get('ordering')
        
        # 构建过滤条件
        for param in ['exam_type', 'candidate_type', 'consultant_id']:
            value = request.query_params.get(param)
            if value:
                filters[param] = value
        
        # 使用缓存方法获取数据
        students = Student.get_list_cached(request.user, filters=filters, search=search, ordering=ordering)
        
        logger.info("成功获取考生列表", extra={
            'count': len(students),
            'filters_applied': filters,
            'search_term': search,
            'from_cache': True  # get_list_cached 内部会处理缓存
        })
        
        # 分页处理（如果需要）
        page_size = request.query_params.get('page_size')
        if page_size:
            try:
                page_size = int(page_size)
                # 简单分页
                start = 0
                end = page_size
                paginated_students = students[start:end]
                return Response({
                    'success': True,
                    'data': paginated_students,
                    'count': len(students),
                    'has_more': len(students) > end
                })
            except (ValueError, TypeError):
                pass
        
        return Response({
            'success': True,
            'data': students,
            'count': len(students)
        })

    # 创建考生
    def create(self, request, *args, **kwargs):
        logger.info("收到创建考生请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'exam_type': request.data.get('exam_type'),
            'optional_subjects': request.data.get('optional_subjects'),
            'provided_fields': list(request.data.keys())
        })

        # 咨询师创建考生时自动指派给自己
        if (getattr(request.user, 'role', None) == 'CS' and 
            not request.user.is_superuser and
            'consultant' not in request.data):
            request.data['consultant'] = request.user.id
            logger.debug("咨询师创建考生，自动指派给自己", extra={
                'user_id': request.user.id,
                'assigned_to_self': True
            })
        
        # WF-CONTRACT-20261007-src(W-5): 兼容前端 form.vue 的 consultant_id 口径
        # 序列化器字段名为 consultant；consultant_id 原会被静默忽略 → 在此归一
        if 'consultant_id' in request.data and 'consultant' not in request.data:
            # request.data 可能是不可变 QueryDict → 先 copy 变可变再写回
            # （DRF Request.data 为只读属性无 setter：copy 后写 _full_data；
            #   纯 dict 同样适用，统一代码路径。提示词字面写法在 DRF 3.16 不可执行，此为等效修正。）
            data = request.data.copy()
            data['consultant'] = data.get('consultant_id')
            request._full_data = data
            logger.info("已归一 consultant_id → consultant", extra={
                'user_id': request.user.id if request.user.is_authenticated else None,
                'role': getattr(request.user, 'role', None),
                'consultant_id': request.data.get('consultant_id'),
            })

        # 预验证考试类型与再选科目的关系
        exam_type = request.data.get('exam_type', 'GK')
        optional_subjects = request.data.get('optional_subjects', '')
        
        try:
            self._validate_exam_subjects(exam_type, optional_subjects)
        except ValidationError as e:
            logger.warning("考生数据验证失败", extra={
                'user_id': request.user.id,
                'username': getattr(request.user, 'username', None),
                'exam_type': exam_type,
                'optional_subjects': optional_subjects,
                'validation_error': str(e)
            })
            return Response({
                'success': False,
                'message': '数据验证失败',
                'errors': {'optional_subjects': str(e)}
            }, status=status.HTTP_400_BAD_REQUEST)
        
        serializer = StudentSerializer(data=request.data)
        if serializer.is_valid():
            student = serializer.save()
            logger.info("考生创建成功", extra={
                'student_id': student.id,
                'student_name': student.name,
                'created_by': request.user.username,
                'consultant_id': student.consultant_id,
                'exam_type': student.exam_type,
                'candidate_type': student.candidate_type
            })
            return Response({
                'success': True,
                'message': '考生创建成功',
                'data': StudentListSerializer(student).data
            }, status=status.HTTP_201_CREATED)
        else:
            logger.warning("考生创建失败", extra={
                'user_id': request.user.id,
                'username': getattr(request.user, 'username', None),
                'errors': serializer.errors,
                'submitted_data': request.data
            })
            return Response({
                'success': False,
                'message': '考生创建失败',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)

    # 验证考试类型与再选科目的关系
    def _validate_exam_subjects(self, exam_type, optional_subjects):
        logger.debug("开始验证考试类型与再选科目关系", extra={
            'exam_type': exam_type,
            'optional_subjects_count': len([subj.strip() for subj in optional_subjects.split(',') if subj.strip()]) if optional_subjects else 0,
            'raw_optional_subjects': optional_subjects
        })
        if exam_type == 'VE':
            # 高职分类考试不允许选择再选科目
            if optional_subjects:
                logger.warning("高职分类考试选择了再选科目", extra={
                    'exam_type': exam_type,
                    'optional_subjects': optional_subjects
                })
                raise ValidationError('高职分类考试不允许选择再选科目')
        elif exam_type == 'GK':
            # 普通高考必须选择两门再选科目
            if not optional_subjects:
                logger.warning("普通高考未选择再选科目", extra={
                    'exam_type': exam_type
                })
                raise ValidationError('普通高考必须选择两门再选科目')
            
            # 解析逗号分隔的科目
            subjects = [subj.strip() for subj in optional_subjects.split(',') if subj.strip()]
            
            # 验证是否选择了两门科目
            if len(subjects) != 2:
                logger.warning("普通高考再选科目数量不正确", extra={
                    'subject_count': len(subjects),
                    'subjects': subjects
                })
                raise ValidationError('普通高考必须且只能选择两门再选科目')
            
            # 验证科目代码有效性
            valid_subjects = ['CH', 'BI', 'PO', 'GE']  # 化学、生物、政治、地理
            for subject in subjects:
                if subject not in valid_subjects:
                    logger.warning("无效的再选科目代码", extra={
                        'invalid_subject': subject,
                        'valid_subjects': valid_subjects
                    })
                    raise ValidationError(f'无效的再选科目代码：{subject}')
            
            # 验证科目不重复
            if len(set(subjects)) != 2:
                logger.warning("再选科目重复", extra={
                    'subjects': subjects
                })
                raise ValidationError('选择的再选科目不能重复')