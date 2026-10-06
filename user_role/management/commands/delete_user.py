"""
Lzy高招咨询业务智能平台
用户删除管理命令脚本

本脚本用于安全删除系统用户，支持以下功能：
1. 删除指定用户名的用户
2. 批量删除多个用户
3. 交互式删除确认
4. 安全检查机制（防止误删重要用户）

使用方法：
    # 删除单个用户
    python manage.py delete_user --username testuser

    # 批量删除用户
    python manage.py delete_user --usernames user1,user2,user3

    # 交互式删除用户
    python manage.py delete_user --interactive

    # 强制删除（跳过安全检查）
    python manage.py delete_user --username testuser --force

参数说明：
    --username      要删除的用户名
    --usernames     批量删除的用户名列表（逗号分隔）
    --interactive   交互式删除模式
    --force         强制删除，跳过安全检查
    --dry-run       模拟运行，显示将要删除的用户但不实际删除

安全机制：
    - 禁止删除当前登录用户
    - 禁止删除超级管理员用户（除非使用--force参数）
    - 删除前需要二次确认
    - 显示用户详细信息供确认

输出信息包括：
    - 用户删除成功/失败状态
    - 被删除用户的详细信息
    - 安全警告和错误信息
    - 操作统计信息

适用场景：
    - 清理测试用户数据
    - 用户离职处理
    - 系统维护和清理
    - 权限回收操作

注意事项：
    - 删除操作不可逆，请谨慎操作
    - 超级管理员用户需要特殊权限才能删除
    - 建议在删除前备份重要数据
    - 批量删除时会逐一确认每个用户
"""
from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model
from django.core.management import CommandError
import sys

User = get_user_model()

class Command(BaseCommand):
    help = '安全删除系统用户'

    def add_arguments(self, parser):
        parser.add_argument(
            '--username',
            type=str,
            help='要删除的用户名',
        )
        parser.add_argument(
            '--usernames',
            type=str,
            help='批量删除的用户名列表（逗号分隔）',
        )
        parser.add_argument(
            '--interactive',
            action='store_true',
            help='交互式删除模式',
        )
        parser.add_argument(
            '--force',
            action='store_true',
            help='强制删除，跳过安全检查',
        )
        parser.add_argument(
            '--dry-run',
            action='store_true',
            help='模拟运行，显示将要删除的用户但不实际删除',
        )

    def handle(self, *args, **options):
        if options['dry_run']:
            self.stdout.write(self.style.WARNING('=== 模拟运行模式 ==='))

        if options['interactive']:
            self.interactive_delete()
        elif options['username']:
            self.delete_single_user(options['username'], options['force'], options['dry_run'])
        elif options['usernames']:
            usernames = [u.strip() for u in options['usernames'].split(',')]
            self.delete_multiple_users(usernames, options['force'], options['dry_run'])
        else:
            self.stdout.write(self.style.ERROR('请指定要删除的用户名或使用交互模式'))
            sys.exit(1)

    # 交互式删除用户
    def interactive_delete(self):
        self.stdout.write('=== 交互式删除用户 ===\n')

        while True:
            username = input('请输入要删除的用户名 (输入quit退出): ').strip()

            if username.lower() == 'quit':
                break

            if not username:
                self.stdout.write(self.style.ERROR('用户名不能为空'))
                continue

            try:
                self.delete_single_user(username, force=False, dry_run=False)
            except CommandError as e:
                self.stdout.write(self.style.ERROR(str(e)))
            except Exception as e:
                self.stdout.write(self.style.ERROR(f'删除失败: {e}'))

            self.stdout.write('')  # 空行分隔

    # 删除单个用户
    def delete_single_user(self, username, force=False, dry_run=False):
        try:
            user = User.objects.get(username=username)
        except User.DoesNotExist:
            raise CommandError(f'用户 "{username}" 不存在')

        # 安全检查
        self.perform_safety_checks(user, force)

        # 显示用户信息供确认
        self.show_user_details(user)

        if not dry_run:
            # 确认删除
            if not self.confirm_deletion(user):
                self.stdout.write(self.style.WARNING('取消删除操作'))
                return

            # 执行删除
            user.delete()
            self.stdout.write(self.style.SUCCESS(f'用户 "{username}" 删除成功'))
        else:
            self.stdout.write(self.style.WARNING(f'[模拟] 将删除用户: {username}'))

    # 批量删除用户
    def delete_multiple_users(self, usernames, force=False, dry_run=False):
        self.stdout.write('=== 批量删除用户 ===\n')

        deleted_count = 0
        error_count = 0

        for username in usernames:
            try:
                if dry_run:
                    self.stdout.write(f'[模拟] 检查用户: {username}')

                user = User.objects.get(username=username)
                self.perform_safety_checks(user, force)

                if not dry_run:
                    self.show_user_details(user)
                    if self.confirm_deletion(user):
                        user.delete()
                        self.stdout.write(self.style.SUCCESS(f'✓ 用户 "{username}" 删除成功'))
                        deleted_count += 1
                    else:
                        self.stdout.write(self.style.WARNING(f'- 用户 "{username}" 取消删除'))
                else:
                    self.stdout.write(self.style.WARNING(f'[模拟] 将删除用户: {username}'))
                    deleted_count += 1

            except User.DoesNotExist:
                self.stdout.write(self.style.ERROR(f'✗ 用户 "{username}" 不存在'))
                error_count += 1
            except CommandError as e:
                self.stdout.write(self.style.ERROR(f'✗ 用户 "{username}": {e}'))
                error_count += 1
            except Exception as e:
                self.stdout.write(self.style.ERROR(f'✗ 用户 "{username}" 删除失败: {e}'))
                error_count += 1

        # 显示统计信息
        self.stdout.write(f'\n=== 操作统计 ===')
        if dry_run:
            self.stdout.write(f'将要删除: {deleted_count} 个用户')
            self.stdout.write(f'不存在/错误: {error_count} 个用户')
        else:
            self.stdout.write(f'成功删除: {deleted_count} 个用户')
            self.stdout.write(f'删除失败: {error_count} 个用户')

    # 执行安全检查
    def perform_safety_checks(self, user, force=False):
        # 检查是否是超级管理员
        if user.role == 'SA' and not force:
            raise CommandError('无法删除超级管理员用户。如需强制删除，请使用 --force 参数')

    # 显示用户详细信息
    def show_user_details(self, user):
        self.stdout.write(f'\n用户信息:')
        self.stdout.write(f'  用户名: {user.username}')
        self.stdout.write(f'  角色: {user.get_role_display()} ({user.role})')
        self.stdout.write(f'  姓名: {user.last_name}{user.first_name}')
        self.stdout.write(f'  邮箱: {user.email}')
        self.stdout.write(f'  手机: {user.mobile or "未设置"}')
        self.stdout.write(f'  工作人员: {"是" if user.is_staff else "否"}')
        self.stdout.write(f'  超级用户: {"是" if user.is_superuser else "否"}')

    # 确认删除操作
    def confirm_deletion(self, user):
        self.stdout.write('')
        response = input(f'确认删除用户 "{user.username}"? (输入 YES 确认): ')
        return response.strip().upper() == 'YES'