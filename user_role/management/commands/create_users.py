"""
Lzy高招咨询业务智能平台
系统用户创建管理命令脚本

本脚本用于创建和管理系统的各类用户角色，支持以下功能：
1. 创建高考咨询师(CS)、数据分析师(AS)、机构管理员(IA)、超级管理员(SA)等角色用户
2. 支持交互式和命令行参数两种创建方式
3. 自动处理用户权限设置和组关联
4. 提供批量创建示例用户功能

使用方法：
    # 交互式创建用户
    python manage.py create_users --interactive

    # 命令行参数创建用户
    python manage.py create_users --username testuser --role SA --email test@example.com --first-name 测试 --last-name 用户

    # 批量创建示例用户
    python manage.py create_users --batch-create

参数说明：
    --username      用户名（必填）
    --role          用户角色，可选值：CS(高考咨询师)、AS(数据分析师)、IA(机构管理员)、SA(超级管理员)
    --email         邮箱地址（必填）
    --first-name    名字（必填）
    --last-name     姓氏（必填）
    --gender        性别，M(男)或F(女)，默认为M
    --mobile        手机号码（可选）
    --birthday      出生日期，格式：YYYY-MM-DD（可选）
    --hire-date     入职时间，格式：YYYY-MM-DD（可选）
    --interactive   交互式创建模式
    --batch-create  批量创建示例用户

输出信息包括：
    - 用户创建成功/失败状态
    - 用户详细信息（角色、权限、组关联等）
    - 错误信息和验证提示

适用场景：
    - 系统初始化时创建管理员用户
    - 批量导入测试用户数据
    - 日常用户管理操作
    - 权限系统测试和验证

注意事项：
    - 超级管理员(SA)只能通过此命令行工具创建，不能通过管理界面创建
    - 用户名必须唯一，重复创建会提示错误
    - 密码长度至少6位，交互模式下需要二次确认
    - 日期格式必须为 YYYY-MM-DD
    - 手机号需符合中国大陆手机号格式
"""
from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.management import CommandError
import getpass
import re

User = get_user_model()

class Command(BaseCommand):
    help = '创建系统用户（支持所有角色类型，包括超级管理员）'

    def add_arguments(self, parser):
        parser.add_argument(
            '--username',
            type=str,
            help='用户名',
        )
        parser.add_argument(
            '--role',
            type=str,
            choices=['CS', 'AS', 'IA', 'SA'],
            help='用户角色 (CS:高考咨询师, AS:数据分析师, IA:机构管理员, SA:超级管理员)',
        )
        parser.add_argument(
            '--email',
            type=str,
            help='邮箱地址',
        )
        parser.add_argument(
            '--first-name',
            type=str,
            help='名字',
        )
        parser.add_argument(
            '--last-name',
            type=str,
            help='姓氏',
        )
        parser.add_argument(
            '--gender',
            type=str,
            choices=['M', 'F'],
            default='M',
            help='性别 (M:男, F:女)',
        )
        parser.add_argument(
            '--mobile',
            type=str,
            help='手机号码',
        )
        parser.add_argument(
            '--birthday',
            type=str,
            help='出生日期 (YYYY-MM-DD格式)',
        )
        parser.add_argument(
            '--hire-date',
            type=str,
            help='入职时间 (YYYY-MM-DD格式)',
        )
        parser.add_argument(
            '--interactive',
            action='store_true',
            help='交互式创建用户',
        )
        parser.add_argument(
            '--batch-create',
            action='store_true',
            help='批量创建示例用户',
        )

    def handle(self, *args, **options):
        if options['batch_create']:
            self.create_sample_users()
            return

        if options['interactive'] or not all([
            options['username'], options['role'], options['email'],
            options['first_name'], options['last_name']
        ]):
            self.interactive_create()
        else:
            self.create_user_from_options(options)

    # 交互式创建用户
    def interactive_create(self):
        self.stdout.write('=== 交互式创建系统用户 ===\n')

        # 获取用户名
        while True:
            username = input('请输入用户名: ').strip()
            if not username:
                self.stdout.write(self.style.ERROR('用户名不能为空'))
                continue
            if User.objects.filter(username=username).exists():
                self.stdout.write(self.style.ERROR(f'用户名 "{username}" 已存在'))
                continue
            break

        # 获取角色
        role_choices = {
            'CS': '高考咨询师',
            'AS': '数据分析师',
            'IA': '机构管理员',
            'SA': '超级管理员'
        }
        self.stdout.write('\n可选角色:')
        for code, name in role_choices.items():
            self.stdout.write(f'  {code}: {name}')

        while True:
            role = input('请选择角色 (CS/AS/IA/SA): ').strip().upper()
            if role not in role_choices:
                self.stdout.write(self.style.ERROR('无效的角色选择'))
                continue
            break

        # 获取基本信息
        email = self.get_valid_email()
        first_name = input('名字: ').strip()
        last_name = input('姓氏: ').strip()

        # 获取可选信息
        gender = self.get_gender()
        mobile = self.get_mobile()
        birthday = self.get_date('出生日期')
        hire_date = self.get_date('入职时间')

        # 获取密码
        password = self.get_password()

        # 确认创建
        self.stdout.write(f'\n确认创建用户信息:')
        self.stdout.write(f'  用户名: {username}')
        self.stdout.write(f'  角色: {role_choices[role]} ({role})')
        self.stdout.write(f'  姓名: {last_name}{first_name}')
        self.stdout.write(f'  邮箱: {email}')

        if input('\n确认创建? (y/N): ').lower() != 'y':
            self.stdout.write(self.style.WARNING('取消创建'))
            return

        # 创建用户
        try:
            user = self.create_user({
                'username': username,
                'role': role,
                'email': email,
                'first_name': first_name,
                'last_name': last_name,
                'gender': gender,
                'mobile': mobile,
                'birthday': birthday,
                'hire_date': hire_date,
                'password': password
            })
            self.stdout.write(self.style.SUCCESS(f'用户 "{username}" 创建成功!'))
            self.show_user_details(user)
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'创建失败: {e}'))

    # 从命令行参数创建用户
    def create_user_from_options(self, options):
        try:
            # 验证必填字段
            if User.objects.filter(username=options['username']).exists():
                raise CommandError(f'用户名 "{options["username"]}" 已存在')

            user_data = {
                'username': options['username'],
                'role': options['role'],
                'email': options['email'],
                'first_name': options['first_name'],
                'last_name': options['last_name'],
                'gender': options['gender'],
                'mobile': options.get('mobile'),
                'birthday': self.parse_date(options.get('birthday')),
                'hire_date': self.parse_date(options.get('hire_date')),
            }

            # 获取密码
            password = getpass.getpass('请输入密码: ')
            confirm_password = getpass.getpass('请确认密码: ')

            if password != confirm_password:
                raise CommandError('两次输入的密码不一致')

            user_data['password'] = password

            user = self.create_user(user_data)
            self.stdout.write(self.style.SUCCESS(f'用户 "{user.username}" 创建成功!'))
            self.show_user_details(user)

        except Exception as e:
            raise CommandError(f'创建失败: {e}')

    # 创建示例用户
    def create_sample_users(self):
        self.stdout.write('=== 创建示例用户 ===\n')

        sample_users = [
            {
                'username': 'admin',
                'role': 'SA',
                'email': 'admin@lzygaokaohelper.com',
                'first_name': '管理员',
                'last_name': '系统',
                'gender': 'M',
                'mobile': '13800138000',
                'password': 'admin123',
                'birthday': '1990-01-01',
                'hire_date': '2020-01-01'
            },
            {
                'username': 'counselor',
                'role': 'CS',
                'email': 'counselor@lzygaokaohelper.com',
                'first_name': '咨询师',
                'last_name': '张',
                'gender': 'F',
                'mobile': '13800138001',
                'password': 'counselor123',
                'birthday': '1990-01-01',
                'hire_date': '2020-01-01'
            },
            {
                'username': 'analyst',
                'role': 'AS',
                'email': 'analyst@lzygaokaohelper.com',
                'first_name': '分析师',
                'last_name': '李',
                'gender': 'M',
                'mobile': '13800138002',
                'password': 'analyst123',
                'birthday': '1990-01-01',
                'hire_date': '2020-01-01'
            },
            {
                'username': 'institution',
                'role': 'IA',
                'email': 'institution@lzygaokaohelper.com',
                'first_name': '管理员',
                'last_name': '王',
                'gender': 'M',
                'mobile': '13800138003',
                'password': 'institution123',
                'birthday': '1990-01-01',
                'hire_date': '2020-01-01'
            }
        ]

        created_count = 0
        for user_data in sample_users:
            try:
                if User.objects.filter(username=user_data['username']).exists():
                    self.stdout.write(self.style.WARNING(f'用户 "{user_data["username"]}" 已存在，跳过'))
                    continue

                user = self.create_user(user_data)
                self.stdout.write(self.style.SUCCESS(f'✓ 创建用户: {user.username} ({user.get_role_display()})'))
                created_count += 1
            except Exception as e:
                self.stdout.write(self.style.ERROR(f'✗ 创建用户 "{user_data["username"]}" 失败: {e}'))

        self.stdout.write(self.style.SUCCESS(f'\n总共创建了 {created_count} 个示例用户'))

    # 创建用户的核心方法
    def create_user(self, user_data):
        # 创建用户
        user = User.objects.create_user(
            username=user_data['username'],
            email=user_data['email'],
            password=user_data['password'],
            first_name=user_data['first_name'],
            last_name=user_data['last_name'],
            role=user_data['role'],
            gender=user_data['gender'],
            mobile=user_data['mobile'],
            birthday=user_data['birthday'],
            hire_date=user_data['hire_date']
        )

        # 设置权限
        if user.role == 'CS':
            user.is_staff = False
            user.is_superuser = False
        elif user.role == 'SA':
            user.is_staff = True
            user.is_superuser = True
        else:
            user.is_staff = True
            user.is_superuser = False

        user.save(update_fields=['is_staff', 'is_superuser'])

        # 同步到用户组
        self.sync_user_to_group(user)

        return user

    # 将用户同步到对应的角色组
    def sync_user_to_group(self, user):
        role_code = user.role
        try:
            group = Group.objects.get(name=role_code)
            user.groups.clear()
            user.groups.add(group)
            self.stdout.write(self.style.SUCCESS(f'  已关联到组: {role_code}'))
        except Group.DoesNotExist:
            self.stdout.write(self.style.WARNING(f'  警告: 组 "{role_code}" 不存在'))

    # 显示用户详细信息
    def show_user_details(self, user):
        self.stdout.write(f'\n用户详细信息:')
        self.stdout.write(f'  用户名: {user.username}')
        self.stdout.write(f'  角色: {user.get_role_display()} ({user.role})')
        self.stdout.write(f'  姓名: {user.last_name}{user.first_name}')
        self.stdout.write(f'  邮箱: {user.email}')
        self.stdout.write(f'  手机: {user.mobile or "未设置"}')
        self.stdout.write(f'  性别: {"男" if user.gender == "M" else "女"}')
        self.stdout.write(f'  工作人员: {"是" if user.is_staff else "否"}')
        self.stdout.write(f'  超级用户: {"是" if user.is_superuser else "否"}')

    # 获取有效的邮箱地址
    def get_valid_email(self):
        email_pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'

        while True:
            email = input('邮箱地址: ').strip()
            if not email:
                self.stdout.write(self.style.ERROR('邮箱地址不能为空'))
                continue
            if not re.match(email_pattern, email):
                self.stdout.write(self.style.ERROR('请输入有效的邮箱地址'))
                continue
            return email

    # 获取性别
    def get_gender(self):
        while True:
            gender = input('性别 (M/F, 默认M): ').strip().upper()
            if not gender:
                return 'M'
            if gender in ['M', 'F']:
                return gender
            self.stdout.write(self.style.ERROR('请输入 M(男) 或 F(女)'))

    # 获取手机号码
    def get_mobile(self):
        mobile_pattern = r'^1[3-9]\d{9}$'

        while True:
            mobile = input('手机号码 (可选): ').strip()
            if not mobile:
                return None
            if re.match(mobile_pattern, mobile):
                return mobile
            self.stdout.write(self.style.ERROR('请输入有效的中国大陆手机号码'))

    # 获取日期
    def get_date(self, field_name):
        while True:
            date_str = input(f'{field_name} (YYYY-MM-DD, 可选): ').strip()
            if not date_str:
                return None
            try:
                return self.parse_date(date_str)
            except ValueError:
                self.stdout.write(self.style.ERROR('请输入正确的日期格式 (YYYY-MM-DD)'))

    # 解析日期字符串
    def parse_date(self, date_str):
        if not date_str:
            return None
        from datetime import datetime
        return datetime.strptime(date_str, '%Y-%m-%d').date()

    # 获取密码
    def get_password(self):
        while True:
            password = getpass.getpass('请输入密码: ')
            if len(password) < 6:
                self.stdout.write(self.style.ERROR('密码长度至少6位'))
                continue
            confirm_password = getpass.getpass('请确认密码: ')
            if password != confirm_password:
                self.stdout.write(self.style.ERROR('两次输入的密码不一致'))
                continue
            return password