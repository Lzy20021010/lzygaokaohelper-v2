"""
Lzy 高招咨询业务智能平台
权限系统验证管理命令脚本

本脚本用于验证和测试 Django 权限系统的功能状态，支持以下功能：
1. 验证整个权限系统的基础组件和配置
2. 测试指定用户的详细权限信息
3. 检查所有数据模型的权限配置状态（包括 core_data、workflow、ai_analysis、user_role）

使用方法：
    # 验证整个权限系统状态
    python manage.py verify_permissions

    # 验证特定用户的权限详情
    python manage.py verify_permissions --test-user username

    # 在 Python shell 中列出当前权限配置
    python manage.py shell -c "from user_role.management.commands.verify_permissions import Command; Command().list_current_permissions()"

输出信息包括：
    - 权限系统组件状态检查
    - 总权限数和自定义导入/导出权限统计
    - 各用户组的权限分配情况
    - 所有应用模块的模型权限配置
    - 指定用户的详细权限信息（直接权限 + 组权限）
    - 关键权限的测试结果
    - 数据分析师权限限制验证

适用场景：
    - 系统部署后的权限配置验证
    - 权限问题排查和诊断
    - 用户权限分配确认
    - 权限系统健康检查

注意事项：
    - 此脚本仅为验证工具，不会修改任何权限配置
    - --test-user 参数需要提供有效的用户名
    - 建议在生产环境中谨慎使用
"""
from django.core.management.base import BaseCommand
from django.contrib.auth.models import Permission, Group
from django.contrib.contenttypes.models import ContentType
from django.contrib.auth import get_user_model
from user_role.models import SystemUser

class Command(BaseCommand):
    help = 'Verify and test permission system functionality'

    def add_arguments(self, parser):
        parser.add_argument(
            '--test-user',
            type=str,
            help='Test permissions for specific username',
        )

    def handle(self, *args, **options):
        if options['test_user']:
            self.test_user_permissions(options['test_user'])
        else:
            self.verify_permission_system()

    # 验证权限系统是否正常工作
    def verify_permission_system(self):
        self.stdout.write('=== 权限系统验证 ===')

        # 检查基本组件
        self.stdout.write('\n1. 检查权限系统组件...')
        try:
            content_type = ContentType.objects.get_for_model(SystemUser)
            self.stdout.write(self.style.SUCCESS('✓ ContentTypes 系统正常'))
        except Exception as e:
            self.stdout.write(self.style.ERROR(f'✗ ContentTypes 系统异常：{e}'))
            return

        # 检查现有权限
        self.stdout.write('\n2. 检查现有权限...')
        total_permissions = Permission.objects.count()
        custom_import_perms = Permission.objects.filter(codename__startswith='import_').count()
        custom_export_perms = Permission.objects.filter(codename__startswith='export_').count()
        self.stdout.write(f'总权限数：{total_permissions}')
        self.stdout.write(f'自定义导入权限数：{custom_import_perms}')
        self.stdout.write(f'自定义导出权限数：{custom_export_perms}')

        # 检查用户组
        self.stdout.write('\n3. 检查用户组...')
        groups = Group.objects.all()
        for group in groups:
            perm_count = group.permissions.count()
            self.stdout.write(f'组 "{group.name}": {perm_count} 项权限')

        # 检查所有应用的模型权限
        self.stdout.write('\n4. 检查各应用模块的模型权限...')

        # 定义各应用需要检查的模型
        apps_models_map = {
            'core_data': [
                'admissioncode',
                'admissionmajorcode',
                'university',
                'majorcatalog',
                'admissiondata',
                'admissionmajorgroup',
                'scoreranktable',
            ],
            'workflow': [
                'student',
                'studentprofile',
                'serviceorder',
                'payment',
                'plan',
                'examyearparam',
            ],
            'ai_analysis': [
                'analysisrequest',
            ],
            'user_role': [
                'systemuser',
            ]
        }

        for app_label, models in apps_models_map.items():
            self.stdout.write(f'\n【{app_label}】应用:')
            for model_name in models:
                content_types = ContentType.objects.filter(
                    model=model_name,
                    app_label=app_label
                )
                if content_types.exists():
                    ct = content_types.first()
                    model_perms = Permission.objects.filter(content_type=ct)

                    # 统计各类权限数量
                    add_perms = model_perms.filter(codename__startswith='add_').count()
                    change_perms = model_perms.filter(codename__startswith='change_').count()
                    delete_perms = model_perms.filter(codename__startswith='delete_').count()
                    view_perms = model_perms.filter(codename__startswith='view_').count()
                    import_perms = model_perms.filter(codename__startswith='import_').count()
                    export_perms = model_perms.filter(codename__startswith='export_').count()

                    self.stdout.write(self.style.SUCCESS(
                        f'  ✓ 模型 "{model_name}": 共{model_perms.count()}项权限 '
                        f'(添加:{add_perms}, 修改:{change_perms}, 删除:{delete_perms}, '
                        f'查看:{view_perms}, 导入:{import_perms}, 导出:{export_perms})'
                    ))
                else:
                    self.stdout.write(self.style.ERROR(f'  ✗ 模型 "{model_name}" 未找到'))

        # 检查组权限分配详情
        self.stdout.write('\n5. 检查组权限分配详情...')
        for group in groups:
            self.stdout.write(f'\n组 "{group.name}" 的权限分布:')

            # 按应用统计权限
            perms_by_app = {}
            for perm in group.permissions.all():
                app_label = perm.content_type.app_label
                if app_label not in perms_by_app:
                    perms_by_app[app_label] = []
                perms_by_app[app_label].append(perm.codename)

            for app_label, codenames in sorted(perms_by_app.items()):
                self.stdout.write(self.style.WARNING(
                    f'  [{app_label}] {len(codenames)}项权限'
                ))
                # 只显示前5个权限，避免输出过长
                for codename in codenames[:5]:
                    self.stdout.write(f'    - {codename}')
                if len(codenames) > 5:
                    self.stdout.write(f'    ... 还有{len(codenames) - 5}项权限')

        # 检查关键自定义权限的存在性
        self.stdout.write('\n6. 检查关键自定义权限...')
        key_custom_permissions = [
            ('import_admissioncode', 'core_data'),
            ('import_university', 'core_data'),
            ('import_majorcatalog', 'core_data'),
            ('import_admissionmajorcode', 'core_data'),
            ('import_admissionmajorgroup', 'core_data'),
            ('import_admissiondata', 'core_data'),
            ('import_scoreranktable', 'core_data'),
            ('import_examyearparam', 'workflow'),
            ('view_analysisrequest', 'ai_analysis'),
        ]

        for codename, app_label in key_custom_permissions:
            exists = Permission.objects.filter(
                codename=codename,
                content_type__app_label=app_label
            ).exists()
            status = '✓' if exists else '✗'
            style_func = self.style.SUCCESS if exists else self.style.WARNING
            self.stdout.write(style_func(f'  {status} {app_label}.{codename}: {"存在" if exists else "不存在"}'))

        self.stdout.write(self.style.SUCCESS('\n✓ 权限系统基础检查完成'))

    # 测试指定用户的权限
    def test_user_permissions(self, username):
        User = get_user_model()

        try:
            user = User.objects.get(username=username)
            self.stdout.write(f'\n=== 用户 {username} 权限详情 ===')

            # 基本信息
            self.stdout.write(f'是否超级用户：{user.is_superuser}')
            self.stdout.write(f'是否活跃：{user.is_active}')
            self.stdout.write(f'是否员工：{user.is_staff}')
            self.stdout.write(f'角色：{getattr(user, "role", "未知")}')

            # 所属组
            groups = list(user.groups.values_list('name', flat=True))
            self.stdout.write(f'所属组：{groups if groups else "无"}')

            # 直接权限
            self.stdout.write('\n直接拥有的权限:')
            direct_perms = user.user_permissions.all()
            if direct_perms:
                for perm in direct_perms:
                    self.stdout.write(f'  - {perm.codename} ({perm.name})')
            else:
                self.stdout.write('  无直接权限')

            # 通过组获得的权限
            self.stdout.write('\n通过组获得的权限:')
            group_permissions = set()
            for group in user.groups.all():
                self.stdout.write(f'组 "{group.name}":')
                for perm in group.permissions.all():
                    group_permissions.add((perm.content_type.app_label, perm.codename))
                    self.stdout.write(f'  - [{perm.content_type.app_label}] {perm.codename}')

            # 按应用分组显示权限
            if group_permissions:
                self.stdout.write('\n权限汇总 (按应用):')
                perms_by_app = {}
                for app_label, codename in group_permissions:
                    if app_label not in perms_by_app:
                        perms_by_app[app_label] = []
                    perms_by_app[app_label].append(codename)

                for app_label, codenames in sorted(perms_by_app.items()):
                    self.stdout.write(self.style.WARNING(f'\n  【{app_label}】{len(codenames)}项权限:'))
                    for codename in sorted(codenames):
                        self.stdout.write(f'    • {codename}')

            # 测试核心导入权限
            self.stdout.write('\n\n核心导入权限测试:')
            core_import_permissions = [
                'core_data.import_admissioncode',
                'core_data.import_university',
                'core_data.import_majorcatalog',
                'core_data.import_admissionmajorcode',
                'core_data.import_admissiondata'
            ]

            for perm_code in core_import_permissions:
                has_perm = user.has_perm(perm_code)
                status = '✓' if has_perm else '✗'
                style_func = self.style.SUCCESS if has_perm else self.style.ERROR
                self.stdout.write(style_func(f'  {status} {perm_code}: {"有权限" if has_perm else "无权限"}'))

            # 测试标准权限
            self.stdout.write('\n标准权限测试 (admissioncode):')
            standard_permissions = [
                'core_data.add_admissioncode',
                'core_data.change_admissioncode',
                'core_data.delete_admissioncode',
                'core_data.view_admissioncode'
            ]

            for perm_code in standard_permissions:
                has_perm = user.has_perm(perm_code)
                status = '✓' if has_perm else '✗'
                style_func = self.style.SUCCESS if has_perm else self.style.ERROR
                self.stdout.write(style_func(f'  {status} {perm_code}: {"有权限" if has_perm else "无权限"}'))

            # 测试 workflow 模块权限
            self.stdout.write('\nWorkflow 模块权限测试 (student):')
            workflow_permissions = [
                'workflow.add_student',
                'workflow.change_student',
                'workflow.view_student',
                'workflow.delete_student',
            ]

            for perm_code in workflow_permissions:
                has_perm = user.has_perm(perm_code)
                status = '✓' if has_perm else '✗'
                style_func = self.style.SUCCESS if has_perm else self.style.ERROR
                self.stdout.write(style_func(f'  {status} {perm_code}: {"有权限" if has_perm else "无权限"}'))

            # 测试 ai_analysis 模块权限
            self.stdout.write('\nAI Analysis 模块权限测试:')
            ai_analysis_permissions = [
                'ai_analysis.view_analysisrequest',
                'ai_analysis.import_analysisrequest',
            ]

            for perm_code in ai_analysis_permissions:
                has_perm = user.has_perm(perm_code)
                status = '✓' if has_perm else '✗'
                style_func = self.style.SUCCESS if has_perm else self.style.ERROR
                self.stdout.write(style_func(f'  {status} {perm_code}: {"有权限" if has_perm else "无权限"}'))

            # 权限访问控制测试
            self.stdout.write('\n权限访问控制测试:')

            # 测试数据分析师是否被限制访问 workflow 和 ai_analysis
            if getattr(user, 'role', None) == 'AS':
                can_view_student = user.has_perm('workflow.view_student')
                can_use_ai_analysis = user.has_perm('ai_analysis.view_analysisrequest')

                if can_view_student:
                    self.stdout.write(self.style.WARNING(
                        '  ⚠ 警告：数据分析师拥有 workflow.view_student 权限（应被限制）'
                    ))
                else:
                    self.stdout.write(self.style.SUCCESS(
                        '  ✓ 正确：数据分析师无 workflow 访问权限'
                    ))

                if can_use_ai_analysis:
                    self.stdout.write(self.style.WARNING(
                        '  ⚠ 警告：数据分析师拥有 ai_analysis 访问权限（应被限制）'
                    ))
                else:
                    self.stdout.write(self.style.SUCCESS(
                        '  ✓ 正确：数据分析师无 ai_analysis 访问权限'
                    ))

            # 测试咨询师是否有 core_data 权限（应该没有）
            elif getattr(user, 'role', None) == 'CS':
                has_core_data_perm = user.has_perm('core_data.view_admissioncode')

                if has_core_data_perm:
                    self.stdout.write(self.style.WARNING(
                        '  ⚠ 警告：高考咨询师拥有 core_data 访问权限（通常应被限制）'
                    ))
                else:
                    self.stdout.write(self.style.SUCCESS(
                        '  ✓ 正确：高考咨询师无 core_data 访问权限'
                    ))

        except User.DoesNotExist:
            self.stdout.write(self.style.ERROR(f'用户 "{username}" 不存在'))

    # 列出当前所有组权限
    def list_current_permissions(self):
        self.stdout.write('\n=== 当前权限配置 ===')
        for group in Group.objects.all():
            self.stdout.write(f'\n组：{group.name}')
            for perm in group.permissions.all():
                self.stdout.write(f'  - {perm.codename} ({perm.name})')