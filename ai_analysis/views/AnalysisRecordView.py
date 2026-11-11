from django.db.models import Q
from rest_framework.views import APIView
from rest_framework.pagination import PageNumberPagination
from workflow.models import Student, StudentProfile
from .BaseAIAnalysisView import BaseAIAnalysisView
from ..permissions import AIAnalysisAccessPermission, IsConsultantOrAdmin
import logging

logger = logging.getLogger(__name__)

class AnalysisRecordPagination(PageNumberPagination):
    # 分析记录分页器
    page_size = 20
    page_size_query_param = 'page_size'
    max_page_size = 100

class AnalysisRecordView(BaseAIAnalysisView, APIView):
    """
    需求分析记录列表视图

    GET /api/analysis-records/
    - 获取当前用户有权限查看的分析记录列表

    Query Parameters:
    - search: 搜索关键词（支持学生姓名、需求文本）
    - strategy: 过滤分析策略（QW/BT/RULE）
    - start_date: 开始日期（ISO 格式）
    - end_date: 结束日期（ISO 格式）
    - page: 页码
    - page_size: 每页数量
    """
    permission_classes = [AIAnalysisAccessPermission, IsConsultantOrAdmin]
    pagination_class = AnalysisRecordPagination()

    # 处理获取分析记录列表的请求
    def get(self, request):
        logger.info("收到分析记录查询请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'query_params': dict(request.query_params)
        })

        # 获取当前用户有权限的学生列表
        user = request.user

        if user.is_superuser or getattr(user, 'role', None) in ['SA', 'IA']:
            logger.debug("超级用户或管理员，可访问所有学生记录")
            students = Student.objects.all()
        elif getattr(user, 'role', None) == 'CS':
            logger.debug("咨询师角色，仅可访问负责的学生", extra={'consultant_id': user.id})
            students = Student.objects.filter(consultant=user)
        else:
            logger.warning("用户无权访问分析记录", extra={'user_id': user.id, 'role': getattr(user, 'role', None)})
            students = Student.objects.none()

        logger.debug("获取到有权限的学生数量", extra={'student_count': students.count()})

        # 获取这些学生的档案
        profiles = StudentProfile.objects.filter(student__in=students)
        logger.debug("初始学生档案查询完成", extra={'profile_count': profiles.count()})

        # 应用过滤条件
        search = request.query_params.get('search')
        if search:
            logger.debug("应用搜索过滤", extra={'search_keyword': search})
            profiles = profiles.filter(
                Q(raw_demand__icontains=search) |
                Q(student__name__icontains=search)
            )

        strategy = request.query_params.get('strategy')
        if strategy:
            logger.debug("应用分析策略过滤", extra={'strategy': strategy})
            profiles = profiles.filter(
                preferences__metadata__src=strategy
            )

        start_date = request.query_params.get('start_date')
        if start_date:
            logger.debug("应用开始日期过滤", extra={'start_date': start_date})
            profiles = profiles.filter(
                preferences__metadata__time__gte=start_date
            )

        end_date = request.query_params.get('end_date')
        if end_date:
            logger.debug("应用结束日期过滤", extra={'end_date': end_date})
            profiles = profiles.filter(
                preferences__metadata__time__lte=end_date
            )

        # 排序（按分析时间倒序）
        profiles = profiles.order_by('-preferences__metadata__time')
        logger.debug("完成排序操作", extra={'order_by': '-preferences__metadata__time'})

        # 分页
        paginated_profiles = self.pagination_class.paginate_queryset(
            profiles, request, view=self
        )
        logger.info("完成分页处理", extra={
            'original_count': profiles.count(),
            'paginated_count': len(paginated_profiles),
            'page_number': request.query_params.get('page', 1),
            'page_size': request.query_params.get('page_size', 20)
        })

        # 构建响应数据
        data = []
        logger.debug("开始构建响应数据", extra={'item_count': len(paginated_profiles)})

        for profile in paginated_profiles:
            item = {
                'id': profile.id,
                'student_id': profile.student.id,
                'student_name': profile.student.name,
                'raw_demand': profile.raw_demand,
                'analysis_time': None,
                'strategy': None,
                'model': None,
                'summary': {}
            }

            # 提取元数据
            if profile.preferences and 'metadata' in profile.preferences:
                meta = profile.preferences['metadata']
                item['analysis_time'] = meta.get('time')
                item['strategy'] = meta.get('src')
                item['model'] = meta.get('model')

                # 摘要信息
                _dim = profile.preferences.get('dim_pref') or {}
                item['summary'] = {
                    'major_count': len(profile.preferences.get('major_preference', [])),
                    'region_count': len(profile.preferences.get('region_preference', [])),
                    'school_nature': _dim.get('school_nature'),
                    'school_level': _dim.get('school_level'),
                    'career_goal': _dim.get('career_goal'),
                }

            data.append(item)

        logger.info("分析记录查询完成", extra={
            'response_data_count': len(data),
            'total_count': profiles.count()
        })

        return self.pagination_class.get_paginated_response({
            'success': True,
            'data': data
        })