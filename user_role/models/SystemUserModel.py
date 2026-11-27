from common.utils.CacheManager import CacheManager
from django.db import models
from django.db.models import Q
from django.core.validators import RegexValidator
from django.contrib.auth.models import AbstractUser, Group, Permission
from django.contrib.auth.models import UserManager


class SystemUserUserManager(UserManager):
    """适配 Django createsuperuser：显式传 role 以调用方为准，缺省 SA。
    BE-DEPLOY-05：save() 以 role 反写 flags，create_superuser 不落 role 则默认'CS'
    ⇒产出 is_superuser=0 假超管（ECS 11-27 实锤）。SA↔双 True 与父类置位收敛一致。"""
    def create_superuser(self, username, email=None, password=None, **extra_fields):
        extra_fields.setdefault('role', 'SA')
        return super().create_superuser(username, email, password, **extra_fields)


class SystemUser(AbstractUser):
    groups = models.ManyToManyField(
        Group,
        verbose_name='groups',
        blank=True,
        help_text='用户所属的组',
        related_name="systemuser_set",
        related_query_name="systemuser"
    )
    user_permissions = models.ManyToManyField(
        Permission,
        verbose_name='user permissions',
        blank=True,
        help_text='用户特定的权限',
        related_name="systemuser_set",
        related_query_name="systemuser"
    )

    objects = SystemUserUserManager()

    SYSTEM_ROLES = (
        ('CS', '高考咨询师'),
        ('AS', '数据分析师'),
        ('IA', '机构管理员'),
        ('SA', '超级管理员'),
    )
    role = models.CharField(
        max_length=2,
        choices=SYSTEM_ROLES,
        default='CS',
        verbose_name="角色"
    )

    gender = models.CharField(
        max_length=1,
        choices=(('M', '男'), ('F', '女')),
        default='M',
        verbose_name="性别"
    )
    birthday = models.DateField(
        blank=False,
        null=True,
        verbose_name="出生日期"
    )
    mobile = models.CharField(
        max_length=11,
        validators=[
            RegexValidator(
                regex=r'^1[3-9]\d{9}$',
                message='请输入有效的中国大陆手机号码',
                code='invalid_mobile'
            )
        ],
        blank=False,
        null=True,
        verbose_name="手机号"
    )
    hire_date = models.DateField(
        blank=False,
        null=True,
        verbose_name="入职时间"
    )

    def save(self, *args, **kwargs):
        # 处理不同角色的权限设置
        if self.role == 'CS':
            # 高考咨询师：不是工作人员，不能登录管理后台
            self.is_staff = False
            self.is_superuser = False
        elif self.role == 'SA':
            # 超级管理员：拥有所有权限
            self.is_staff = True
            self.is_superuser = True
        else:
            # 其他角色（数据分析师、机构管理员）：是工作人员
            self.is_staff = True
            self.is_superuser = False

        # 保存前清除旧缓存（避免脏数据）
        self._clear_cache()

        # 保存用户基本信息
        super().save(*args, **kwargs)

        # 保存后刷新缓存
        self._refresh_cache()

    # 清除与该用户相关的所有缓存
    def _clear_cache(self):
        if hasattr(self, 'id') and self.id:
            # 清除用户信息缓存
            cache_key = CacheManager.get_key('user_role', 'user', self.id)
            CacheManager.delete(cache_key)

            # 清除权限缓存
            CacheManager.delete_pattern(f'ur:perm:{self.id}:*')

            # 清除用户名缓存
            if hasattr(self, 'username') and self.username:
                cache_key = CacheManager.get_key('user_role', 'user', f'username:{self.username}')
                CacheManager.delete(cache_key)

    # 刷新用户缓存数据
    def _refresh_cache(self):
        if not hasattr(self, 'id') or not self.id:
            return

        # 构建用户数据字典
        user_data = {
            'id': self.id,
            'username': self.username,
            'email': self.email,
            'first_name': self.first_name,
            'last_name': self.last_name,
            'role': self.role,
            'is_superuser': self.is_superuser,
            'is_staff': self.is_staff,
            'is_active': self.is_active,
            'gender': self.gender,
            'mobile': self.mobile,
            'birthday': str(self.birthday) if self.birthday else None,
            'hire_date': str(self.hire_date) if self.hire_date else None,
        }

        # 获取模块默认超时时间
        timeout = CacheManager.get_module_timeout('user_role')
        
        # 缓存用户基本信息
        cache_key = CacheManager.get_key('user_role', 'user', self.id)
        CacheManager.set(cache_key, user_data, timeout=timeout)

        # 缓存用户名到 ID 的映射（方便通过用户名查找）
        username_cache_key = CacheManager.get_key('user_role', 'user', f'username:{self.username}')
        CacheManager.set(username_cache_key, self.id, timeout=timeout)

    @classmethod
    def get_cached(cls, user_id: int):
        """
        从缓存获取用户数据（类方法）

        Args:
            user_id: 用户 ID

        Returns:
            用户数据字典或 None
        """
        cache_key = CacheManager.get_key('user_role', 'user', user_id)

        # 尝试从缓存获取
        data = CacheManager.get(cache_key)
        if data:
            return data

        # 从数据库获取并缓存
        try:
            user = cls.objects.get(pk=user_id)
            data = {
                'id': user.id,
                'username': user.username,
                'email': user.email,
                'first_name': user.first_name,
                'last_name': user.last_name,
                'role': user.role,
                'is_superuser': user.is_superuser,
                'is_staff': user.is_staff,
                'is_active': user.is_active,
                'gender': user.gender,
                'mobile': user.mobile,
                'birthday': str(user.birthday) if user.birthday else None,
                'hire_date': str(user.hire_date) if user.hire_date else None,
                'groups': list(user.groups.values_list('id', 'name')),
            }

            # 使用模块默认超时时间
            timeout = CacheManager.get_module_timeout('user_role')
            CacheManager.set(cache_key, data, timeout=timeout)
            return data
        except cls.DoesNotExist:
            return None

    @classmethod
    def get_by_username_cached(cls, username: str):
        """
        通过用户名从缓存获取用户 ID（类方法）

        Args:
            username: 用户名

        Returns:
            用户 ID 或 None
        """
        # 先尝试从缓存获取用户 ID
        cache_key = CacheManager.get_key('user_role', 'user', f'username:{username}')
        user_id = CacheManager.get(cache_key)

        if user_id is not None:
            # 再从缓存获取用户详情
            return cls.get_cached(user_id)

        # 缓存未命中，从数据库查询
        try:
            user = cls.objects.get(username=username)
            # 触发缓存更新
            return cls.get_cached(user.id)
        except cls.DoesNotExist:
            return None

    @classmethod
    def get_list_cached(cls, filters: dict = None, search: str = None):
        """
        从缓存获取用户列表（类方法）
        
        Args:
            filters: 过滤条件字典，如 {'role': 'CS', 'is_active': True}
            search: 搜索关键词（用户名、姓名、手机、邮箱）
        
        Returns:
            用户列表数据
        """
        # 生成缓存键
        filter_parts = []
        if filters:
            filter_parts.extend(f"{k}-{v}" for k, v in sorted(filters.items()))
        if search:
            filter_parts.append(f"search-{search}")
        
        filter_str = '_'.join(filter_parts) if filter_parts else 'all'
        cache_key = CacheManager.get_key('user_role', 'user', f'list:{filter_str}')
        
        # 尝试从缓存获取
        data = CacheManager.get(cache_key)
        if data:
            return data
        
        # 从数据库查询
        queryset = cls.objects.all()
        
        # 应用过滤条件
        if filters:
            queryset = queryset.filter(**filters)
        
        # 应用搜索
        if search:
            queryset = queryset.filter(
                Q(username__icontains=search) |
                Q(first_name__icontains=search) |
                Q(last_name__icontains=search) |
                Q(mobile__icontains=search) |
                Q(email__icontains=search)
            )
        
        # 序列化数据
        data = list(queryset.values(
            'id', 'username', 'first_name', 'last_name', 'email',
            'role', 'gender', 'mobile', 'is_active', 'is_staff', 
            'is_superuser', 'last_login', 'hire_date'
        ).order_by('-id'))
        
        # 使用模块默认超时时间
        timeout = CacheManager.get_module_timeout('user_role')
        CacheManager.set(cache_key, data, timeout=timeout)
        return data
    
    @classmethod
    def get_users_by_role_cached(cls, role: str):
        """
        获取指定角色的所有用户（带缓存）
        
        Args:
            role: 角色代码（如 'CS', 'SA'）
        
        Returns:
            用户列表
        """
        cache_key = CacheManager.get_key('user_role', 'user', f'role:{role}')
        
        # 尝试缓存
        data = CacheManager.get(cache_key)
        if data:
            return data
        
        # 查询数据库
        users = list(cls.objects.filter(role=role, is_active=True).values(
            'id', 'username', 'first_name', 'last_name', 'email', 'mobile'
        ))
        
        # 使用模块默认超时时间
        timeout = CacheManager.get_module_timeout('user_role')
        CacheManager.set(cache_key, users, timeout=timeout)
        return data
    
    @classmethod
    def clear_list_cache(cls):
        # 清除用户列表相关的缓存
        CacheManager.delete_pattern('ur:user:list:*')
        CacheManager.delete_pattern('ur:user:role:*')
        # logger.info("✓ 已清除用户列表缓存")

    def has_perm_cached(self, perm_codename: str) -> bool:
        """
        检查用户权限（带缓存）

        Args:
            perm_codename: 权限代码（如 'core_data.import_admissioncode'）

        Returns:
            是否有权限
        """
        # 超级管理员直接返回 True（可缓存）
        if self.is_superuser:
            return True

        # 构建权限缓存键
        cache_key = CacheManager.get_key(
            'user_role',
            'permission',
            f'{self.id}:{perm_codename}'
        )

        # 尝试从缓存获取
        has_perm = CacheManager.get(cache_key)
        if has_perm is not None:
            return has_perm

        # 执行权限检查（调用 Django 原生方法）
        has_perm = self.has_perm(perm_codename)

        # 使用模块默认超时时间
        timeout = CacheManager.get_module_timeout('user_role')
        CacheManager.set(cache_key, has_perm, timeout=timeout)

        return has_perm

    # 清除该用户的所有权限缓存
    def clear_permission_cache(self):
        CacheManager.delete_pattern(f'ur:perm:{self.id}:*')

    # 获取当前角色对应的组名
    def get_role_group_name(self):
        return self.role

    class Meta:
        verbose_name = "系统用户"
        verbose_name_plural = "系统用户"