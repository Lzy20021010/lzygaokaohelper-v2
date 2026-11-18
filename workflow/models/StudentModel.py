from django.utils import timezone
from common.utils.CacheManager import CacheManager
from django.db import models
from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator
from django.contrib.auth import get_user_model
from datetime import datetime

from common.province import PROVINCE_CHOICES

User = get_user_model()

class Student(models.Model):
    # 考生姓名
    name = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        verbose_name="姓名",
    )

    # 考生性别
    gender = models.CharField(
        max_length=1,
        choices=(('M', '男'), ('F', '女')),
        default='M',
        verbose_name="性别"
    )

    # 手机号
    mobile = models.CharField(
        max_length=11,
        validators=[
            RegexValidator(
                regex=r'^1[3-9]\d{9}$',
                message='请输入有效的中国大陆手机号码',
                code='invalid_mobile'
            )
        ],
        blank=True,
        null=True,
        verbose_name="手机号"
    )

    # 微信号
    wechat = models.CharField(
        max_length=20,
        verbose_name="微信号"
    )

    # 考生来源地
    origin_area = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        verbose_name="来源地"
    )

    # 来源平台（友商/渠道标识，CR-005；自由文本可空，无 choices）
    source_platform = models.CharField(
        max_length=50,
        blank=True,
        null=True,
        verbose_name="来源平台",
    )

    # 高考省份（考生高考所在省；与 candidate_type 的省份维度独立并存、不做交叉校验，CR-005）
    exam_province = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        choices=PROVINCE_CHOICES,
        verbose_name="高考省份",
        help_text="存两位缩写：FJ=福建，JS=江苏",
    )

    # 高中阶段毕业学校（CR-005）
    high_school = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        verbose_name="高中阶段毕业学校",
    )

    # 招生年份
    admission_year = models.PositiveIntegerField(
        validators=[RegexValidator(r'^\d{4}$', message="招生年份必须为4位数字")],
        default=datetime.now().year,
        verbose_name="招生年份"
    )

    # 考试类型
    EXAM_TYPE_CHOICES = [
        ('GK', '普通高考'),
        ('VE', '高职分类考试'),
    ]
    exam_type = models.CharField(
        max_length=2,
        choices=EXAM_TYPE_CHOICES,
        default='GK',
        verbose_name="考试类型"
    )

    # 考生类别（根据考试类型和招生年份动态获取考生类别选项）
    def get_candidate_type_choices(self, exam_type=None, admission_year=None):
        # 使用实例的值作为默认值
        if exam_type is None:
            exam_type = self.exam_type
        if admission_year is None:
            admission_year = self.admission_year

        if exam_type == 'GK':
            return [
                ('WL', '物理组'),
                ('LS', '历史组'),
            ]
        elif exam_type == 'VE':
            if admission_year <= 2026:
                return [
                    ('GS', '面向高中生类'),
                    ('NL', '农林类'),
                    ('XM', '畜牧类'),
                    ('FY', '渔业类'),
                    ('TM', '土木工程类'),
                    ('ZZ', '制造类'),
                    ('DG', '电工类'),
                    ('DZ', '电子类'),
                    ('HG', '化工类'),
                    ('MZ', '纺织类'),
                    ('FZ', '服装类'),
                    ('SP', '食品类'),
                    ('QC', '汽车类'),
                    ('GD', '城市轨道交通类'),
                    ('TD', '铁道运输类'),
                    ('HY', '航运技术管理类'),
                    ('CP', '计算机类'),
                    ('YW', '医药卫生类'),
                    ('XS', '形象设计类'),
                    ('CJ', '财经管理类'),
                    ('SM', '商贸管理类'),
                    ('WG', '物流管理类'),
                    ('LY', '旅游服务类'),
                    ('CY', '餐饮类'),
                    ('MS', '美术与设计类'),
                    ('YY', '音乐与表演类'),
                    ('GB', '广播影视类'),
                    ('TY', '体育类'),
                    ('JY', '教育类'),
                    ('BG', '办公事务类'),
                    ('GG', '公共管理与服务类'),
                ]
            else:
                return [
                    ('GS', '面向高中生类'),
                    ('SW', '生物类'),
                    ('TJ', '土建类'),
                    ('HX', '化学类'),
                    ('JX', '机械类'),
                    ('DG', '电工类'),
                    ('MS', '美术类'),
                    ('XX', '信息类'),
                    ('YW', '医卫类'),
                    ('JG', '经管类'),
                    ('JY', '教育类'),
                    ('LY', '旅游类'),
                    ('BY', '表演类'),
                ]
        return []

    # 获取考生类别的显示名称
    def get_candidate_type_display(self):
        try:
            choices = self.get_candidate_type_choices()
            choice_dict = dict(choices)
            return choice_dict.get(self.candidate_type, self.candidate_type)
        except:
            return self.candidate_type

    # 考生类别字段
    candidate_type = models.CharField(
        max_length=2,
        verbose_name="考生类别"
    )

    # 再选科目字段（多选，最多选择两项）
    optional_subjects = models.CharField(
        max_length=6,  # 最多存储两个选项
        blank=True,
        null=True,
        verbose_name="再选科目",
        help_text="请选择两项再选科目，用逗号分隔（如：CH,GE）"
    )

    # 考生成绩
    score = models.CharField(
        max_length=10,
        blank=True,
        null=True,
        verbose_name="成绩"
    )

    # 考生位次
    rank = models.CharField(
        max_length=10,
        blank=True,
        null=True,
        verbose_name="位次"
    )

    # VE 人工等位分（M4-3-OC-4，形态 D）：VE 无官方一分一段表，顾问在系统外算好等位分后录入。
    #   🔴 只进「单点换算值」，一分一段表不进系统（项目初始红线）。
    #   🔴 必须 CharField（与 score/rank 同型、同 _parse_score 口径），禁 Decimal/Float。
    #   🔴 独立字段：**不改写** score/rank（VE 的 score 是技能测试分，口径完全不同）。
    manual_eq_score = models.CharField(
        max_length=10,
        blank=True,
        null=True,
        verbose_name="VE人工等位分",
        help_text="顾问在系统外换算的等位分，仅 VE-GS 类用于定档"
    )

    # 来源留痕：advisor=顾问手工录入 / import=批量导入（审计必需，禁空）
    manual_eq_source = models.CharField(
        max_length=20,
        blank=True,
        null=True,
        choices=[('advisor', '顾问录入'), ('import', '批量导入')],
        verbose_name="等位分来源"
    )

    # 最终录取结果（工作台七段进度中唯一需人工录入的段，其余六段全部派生）
    #   🔴 自由文本，不做外键：调剂、征集志愿常录到库外院校专业，选库会卡住录入。
    #   🔴 两字段相互独立，任一非空即视为「已录取」。
    final_admission_school = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        verbose_name="最终录取院校",
    )

    final_admission_major_name = models.CharField(
        max_length=100,
        blank=True,
        null=True,
        verbose_name="最终录取专业",
    )

    # 考生体检情况
    health_restrictions = models.TextField(
        '体检情况',
    )  # 存储受限代码或描述

    # 负责咨询师
    consultant = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        related_name='students',
        verbose_name='负责咨询师'
    )

    # 接单时间
    order_date = models.DateField(
        verbose_name="接单时间"
    )

    def clean(self):
        # 验证负责咨询师不能是数据分析师
        if self.consultant and getattr(self.consultant, 'role', None) == 'AS':
            raise ValidationError('数据分析师不能作为考生的负责咨询师')

        # 验证考生类别与考试类型、招生年份的匹配性
        if self.candidate_type:
            valid_choices = [choice[0] for choice in self.get_candidate_type_choices()]
            if self.candidate_type not in valid_choices:
                exam_type_display = dict(self.EXAM_TYPE_CHOICES).get(self.exam_type, self.exam_type)
                raise ValidationError(
                    f'考生类别 "{self.candidate_type}" 与考试类型 "{exam_type_display}" '
                    f'和招生年份 "{self.admission_year}" 不匹配'
                )

        # 验证考试类型与再选科目的关系
        self._validate_optional_subjects()

        super().clean()

    def _validate_optional_subjects(self):
        # 验证再选科目与考试类型的关系
        if self.exam_type == 'VE':
            # 高职分类考试不允许选择再选科目（如果填写了）
            if self.optional_subjects:
                raise ValidationError('高职分类考试不允许选择再选科目')
        elif self.exam_type == 'GK':
            # 普通高考：如果不填写再选科目，则跳过验证（可选字段）
            if not self.optional_subjects:
                return  # 允许为空
                
            # 但如果填写了，必须按原标准校验
            # 解析逗号分隔的科目
            subjects = [subj.strip() for subj in self.optional_subjects.split(',') if subj.strip()]
                
            # 验证是否选择了两门科目
            if len(subjects) != 2:
                raise ValidationError('普通高考必须且只能选择两门再选科目')
                
            # 验证科目代码有效性
            OPTIONAL_SUBJECTS = [
                ('CH', '化学'),
                ('BI', '生物'),
                ('PO', '政治'),
                ('GE', '地理'),
            ]
            valid_subjects = [choice[0] for choice in OPTIONAL_SUBJECTS]
            for subject in subjects:
                if subject not in valid_subjects:
                    raise ValidationError(f'无效的再选科目代码：{subject}')
                
            # 验证科目不重复
            if len(set(subjects)) != 2:
                raise ValidationError('选择的再选科目不能重复')

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self._clear_cache()
        # 额外清除列表缓存，确保数据一致性
        Student.clear_list_cache()

    def delete(self, *args, **kwargs):
        # 额外清除列表缓存，确保数据一致性
        Student.clear_list_cache()
        self._clear_cache()
        super().delete(*args, **kwargs)

    def _clear_cache(self):
        # 清除单个学生缓存
        cache_key = CacheManager.get_key('workflow', 'student', self.id)
        CacheManager.delete(cache_key)

        # 清除档案缓存
        cache_key = CacheManager.get_key('workflow', 'profile', self.id)
        CacheManager.delete(cache_key)

        # 清除咨询师的学生列表缓存
        # 🔴 CACHE-INV-1-OC-1：列表键始终按 user-{id} 生成（见 get_cached_list 的 filter_parts），
        #    全库不存在 consultant-{id} 键族 ⇒ 本行恒删 0 键（历史遗留）。
        #    真正的失效由下一行全量删除覆盖；**禁止**据此把下一行收窄成按顾问删。
        if hasattr(self, 'consultant') and self.consultant:
            CacheManager.delete_pattern(f'wf:student:list:consultant-{self.consultant.id}:*')
        
        # 清除所有学生列表缓存（因为列表可能包含该学生）
        CacheManager.delete_pattern('wf:student:list:*')

    @classmethod
    def get_cached(cls, student_id: int):
        cache_key = CacheManager.get_key('workflow', 'student', student_id)

        data = CacheManager.get(cache_key)
        if data:
            return data

        try:
            student = cls.objects.get(pk=student_id)
            consultant_display = None
            if student.consultant:
                name = student.consultant.first_name or student.consultant.last_name or student.consultant.username
                username = student.consultant.username
                if name and name != username:
                    consultant_display = f"{name} ({username})"
                else:
                    consultant_display = username
            
            data = {
                'id': student.id,
                'name': student.name,
                'gender': student.gender,
                'mobile': student.mobile,
                'wechat': student.wechat,
                'origin_area': student.origin_area,
                'source_platform': student.source_platform,
                'exam_province': student.exam_province,
                'high_school': student.high_school,
                'admission_year': student.admission_year,
                'exam_type': student.exam_type,
                'exam_type_display': student.get_exam_type_display(),
                'candidate_type': student.candidate_type,
                'candidate_type_display': student.get_candidate_type_display(),
                'optional_subjects': student.optional_subjects,
                'score': student.score,
                'rank': student.rank,
                'health_restrictions': student.health_restrictions,
                'consultant_id': student.consultant_id if student.consultant else None,
                'consultant_name': student.consultant.username if student.consultant else None,
                'consultant_display': consultant_display,
                'order_date': str(student.order_date) if student.order_date else None,
                # Q-03：详情接口优先返回本缓存，缺这两个键 ⇒ 前端永远读不到人工等位分
                'manual_eq_score': student.manual_eq_score,
                'manual_eq_source': student.manual_eq_source,
                'final_admission_school': student.final_admission_school,
                'final_admission_major_name': student.final_admission_major_name,
            }

            # 使用模块默认超时时间
            timeout = CacheManager.get_module_timeout('workflow')
            CacheManager.set(cache_key, data, timeout=timeout)
            return data
        except cls.DoesNotExist:
            return None
    
    @classmethod
    def get_list_cached(cls, user, filters: dict = None, search: str = None, ordering: str = None):
        """
        从缓存获取学生列表（带权限过滤）
        
        Args:
            user: 当前用户，用于权限控制
            filters: 过滤条件字典
            search: 搜索关键词
            ordering: 排序字段，支持 'id', '-id', 'name', '-name' 等
        
        Returns:
            学生列表数据
        """
        from django.db.models import Q
        
        # 生成缓存键（包含用户 ID、过滤条件、搜索词和排序字段以区分权限和数据）
        filter_parts = [f'user-{user.id}']
        if filters:
            filter_parts.extend(f"{k}-{v}" for k, v in sorted(filters.items()))
        if search:
            filter_parts.append(f"search-{search}")
        if ordering:
            filter_parts.append(f"ordering-{ordering}")
        
        filter_str = '_'.join(filter_parts)
        cache_key = CacheManager.get_key('workflow', 'student', f'list:{filter_str}')
        
        # 尝试从缓存获取
        data = CacheManager.get(cache_key)
        if data:
            return data
        
        # 基于角色构建查询集
        queryset = cls.objects.all()
        
        # 超级管理员可以看到所有考生
        if user.is_superuser or getattr(user, 'role', None) == 'SA':
            pass  # 不需要过滤
        # 机构管理员（IA）不能看到 SA 带的考生
        elif getattr(user, 'role', None) == 'IA':
            from user_role.models import SystemUser
            sa_users = SystemUser.objects.filter(role='SA').values_list('id', flat=True)
            queryset = queryset.exclude(consultant__in=sa_users)
        # 咨询师只能看到自己负责的考生
        elif getattr(user, 'role', None) == 'CS':
            queryset = queryset.filter(consultant=user)
        # 其他角色无权访问
        else:
            return []
        
        # 应用过滤条件
        if filters:
            queryset = queryset.filter(**filters)
        
        # 应用搜索
        if search:
            queryset = queryset.filter(
                Q(name__icontains=search) |
                Q(mobile__icontains=search) |
                Q(wechat__icontains=search)
            )
        
        # 序列化数据
        queryset = queryset.order_by(ordering) if ordering else queryset.order_by('-order_date', 'name')
        data = list(queryset.values(
            'id', 'name', 'gender', 'mobile', 'wechat',
            'admission_year', 'exam_type', 'candidate_type', 'optional_subjects',
            'score', 'rank', 'consultant_id', 'consultant', 'order_date'
        ))
        
        # 使用模块默认超时时间
        timeout = CacheManager.get_module_timeout('workflow')
        CacheManager.set(cache_key, data, timeout=timeout)
        return data

    # 清除所有学生列表缓存
    @classmethod
    def clear_list_cache(cls):
        CacheManager.delete_pattern('wf:student:list:*')

class StudentProfile(models.Model):
    student = models.OneToOneField(
        Student,
        on_delete=models.CASCADE,
        related_name='profile'
    )
    raw_demand = models.TextField('原始需求文本')  # 如"想报铁路大专，就业好，可当兵"
    preferences = models.JSONField(
        '量化偏好',
        default=dict
    )  # 存储结构化偏好向量
    geo_recommendations = models.JSONField(
        '地域推荐结果',
        default=dict
    )  # 城市列表+专升本路径
    notes = models.TextField(
        blank=True,
        null=True,
        verbose_name="咨询备注",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self._clear_cache()
        # 额外清除列表缓存，确保数据一致性
        Student.clear_list_cache()

    def delete(self, *args, **kwargs):
        self._clear_cache()
        # 额外清除列表缓存，确保数据一致性
        Student.clear_list_cache()
        super().delete(*args, **kwargs)

    # 清除与学生档案相关的缓存
    def _clear_cache(self):
        # 清除单个档案缓存
        if hasattr(self, 'id') and self.id:
            cache_key = CacheManager.get_key('workflow', 'profile', self.id)
            CacheManager.delete(cache_key)
        
        # 清除关联学生的档案缓存
        if hasattr(self, 'student_id') and self.student_id:
            cache_key = CacheManager.get_key('workflow', 'profile', f'student:{self.student_id}')
            CacheManager.delete(cache_key)

    # 从缓存获取学生档案详情
    @classmethod
    def get_cached(cls, profile_id: int):
        cache_key = CacheManager.get_key('workflow', 'profile', profile_id)

        data = CacheManager.get(cache_key)
        if data:
            return data

        try:
            profile = cls.objects.get(pk=profile_id)
            data = {
                'id': profile.id,
                'student_id': profile.student_id,
                'student_name': profile.student.name if profile.student else None,
                'consultant_name': profile.student.consultant.username if profile.student and profile.student.consultant else None,
                'exam_type': profile.student.exam_type if profile.student else None,
                'exam_type_display': profile.student.get_exam_type_display() if profile.student else None,
                'candidate_type': profile.student.candidate_type if profile.student else None,
                'candidate_type_display': profile.student.get_candidate_type_display() if profile.student else None,
                'raw_demand': profile.raw_demand,
                'preferences': profile.preferences,
                'geo_recommendations': profile.geo_recommendations,
                'notes': profile.notes,
                'created_at': str(timezone.localtime(profile.created_at)) if profile.created_at else None,
            }

            # 使用模块默认超时时间
            timeout = CacheManager.get_module_timeout('workflow')
            CacheManager.set(cache_key, data, timeout=timeout)
            return data
        except cls.DoesNotExist:
            return None

    # 通过学生 ID 从缓存获取档案
    @classmethod
    def get_by_student_cached(cls, student_id: int):
        # 生成缓存键
        cache_key = CacheManager.get_key('workflow', 'profile', f'student:{student_id}')
        
        # 尝试从缓存获取
        data = CacheManager.get(cache_key)
        if data:
            return data
        
        # 从数据库查询
        try:
            profile = cls.objects.get(student_id=student_id)
            
            # 构建数据
            data = {
                'id': profile.id,
                'student_id': profile.student_id,
                'student_name': profile.student.name if profile.student else None,
                'consultant_name': profile.student.consultant.username if profile.student and profile.student.consultant else None,
                'exam_type': profile.student.exam_type if profile.student else None,
                'exam_type_display': profile.student.get_exam_type_display() if profile.student else None,
                'candidate_type': profile.student.candidate_type if profile.student else None,
                'candidate_type_display': profile.student.get_candidate_type_display() if profile.student else None,
                'raw_demand': profile.raw_demand,
                'preferences': profile.preferences,
                'geo_recommendations': profile.geo_recommendations,
                'notes': profile.notes,
                'created_at': str(timezone.localtime(profile.created_at)) if profile.created_at else None,
            }
            
            # 写入缓存
            timeout = CacheManager.get_module_timeout('workflow')
            CacheManager.set(cache_key, data, timeout=timeout)
            
            return data
        except cls.DoesNotExist:
            return None

    # 清除指定学生的档案缓存
    @classmethod
    def clear_by_student_cache(cls, student_id: int):
        cache_key = CacheManager.get_key('workflow', 'profile', f'student:{student_id}')
        CacheManager.delete(cache_key)