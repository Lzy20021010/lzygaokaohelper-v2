"""
Lzy高招咨询业务智能平台
权限初始化管理命令脚本

本脚本用于初始化和管理Django用户组权限系统，支持以下功能：
1. 初始化预定义的用户组权限配置
2. 清除组与权限的对应关系（安全操作）
3. 删除指定用户组
4. 删除指定组的特定权限

使用方法：
    # 初始化所有预定义权限配置
    python manage.py init_permissions

    # 只清除组与权限的对应关系（最安全的操作）
    python manage.py init_permissions --clear-group-permissions

    # 删除特定用户组
    python manage.py init_permissions --remove-group analyst counselor

    # 删除特定组的特定权限
    python manage.py init_permissions --remove-permissions "admin:delete_university" "analyst:import_admissioncode"

注意事项：
    - --clear-group-permissions 参数只会清除权限分配关系，不会删除用户组和权限定义
    - 删除操作不可逆，请谨慎使用
    - 建议在执行前备份数据库
    - 权限配置在 GROUP_PERM_MAP 中定义，可根据需要修改

权限配置说明：
    admin组：系统管理员，拥有所有模型的完整权限
    analyst组：数据分析师，拥有查看和导入权限
    counselor组：咨询师，可根据需要配置特定权限
"""
from django.core.management.base import BaseCommand
from django.contrib.auth.models import Permission, Group
from django.contrib.contenttypes.models import ContentType
from user_role.models import SystemUser

class Command(BaseCommand):
    help = 'Initialize group permissions with detailed mapping'

    def add_arguments(self, parser):
        parser.add_argument(
            '--clear-group-permissions',
            action='store_true',
            help='Clear only the permission assignments for all groups (keep groups and permissions)',
        )
        parser.add_argument(
            '--remove-group',
            nargs='+',
            help='Remove specific groups (space separated)',
        )
        parser.add_argument(
            '--remove-permissions',
            nargs='+',
            help='Remove specific permissions for groups (format: group_name:permission_codename)',
        )

    def handle(self, *args, **options):
        # 处理命令行参数
        if options['clear_group_permissions']:
            self.clear_group_permissions()
            return

        if options['remove_group']:
            self.remove_groups(options['remove_group'])
            return

        if options['remove_permissions']:
            self.remove_specific_permissions(options['remove_permissions'])
            return

        # 1. 定义完整的权限映射
        GROUP_PERM_MAP = {
            'IA': {
                'models': [
                    # core_data 模块 - 核心招生数据
                    'admissioncode',
                    'admissionmajorcode',
                    'university',
                    'majorcatalog',
                    'admissiondata',
                    'admissionmajorgroup',
                    'scoreranktable',
                    # user_role 模块 - 用户管理
                    'systemuser',
                    # workflow 模块 - 工作流管理
                    'student',
                    'studentprofile',
                    'serviceorder',
                    'payment',
                    'plan',
                    'examyearparam',   # M4-3-OC-9b：考情参数（IA 应急改数通道）
                    # ai_analysis 模块 - 智能分析
                    'analysisrequest',
                ],
                'actions': ['add', 'change', 'delete', 'view', 'import']
            },
            'AS': {
                'models': [
                    # core_data 模块 - 核心招生数据
                    'admissioncode',
                    'admissionmajorcode',
                    'university',
                    'majorcatalog',
                    'admissiondata',
                    'admissionmajorgroup',
                    'scoreranktable'
                ],
                'actions': ['add', 'change', 'delete', 'view', 'import']
            },
            'CS': {
                'models': [
                    # workflow 模块 - 考生管理相关
                    'student',
                    'studentprofile',
                    'serviceorder',
                    'payment',
                    'plan',
                    # ai_analysis 模块 - 智能分析功能
                    'analysisrequest',
                ],
                'actions': ['add', 'change', 'delete', 'view']
            }
        }

        # 2. 创建或更新组权限
        for group_name, config in GROUP_PERM_MAP.items():
            group, created = Group.objects.get_or_create(name=group_name)
            group.permissions.clear()  # 清除旧权限

            # 只有包含 'models' 配置的组才处理模型权限
            if 'models' in config and 'actions' in config:
                # 添加模型权限
                for model_name in config['models']:
                    try:
                        # 使用更精确的查询，避免MultipleObjectsReturned错误
                        content_types = ContentType.objects.filter(model=model_name)

                        if content_types.count() == 0:
                            self.stdout.write(self.style.WARNING(
                                f'内容类型不存在: {model_name}'
                            ))
                            continue
                        elif content_types.count() > 1:
                            # 如果有多个，选择正确的应用
                            # 优先选择core_data应用中的模型
                            core_data_ct = content_types.filter(app_label='core_data').first()
                            if core_data_ct:
                                content_type = core_data_ct
                            else:
                                # 否则选择第一个
                                content_type = content_types.first()
                                self.stdout.write(self.style.WARNING(
                                    f'发现多个内容类型 {model_name}，使用: {content_type.app_label}'
                                ))
                        else:
                            content_type = content_types.first()
                        
                        for action in config['actions']:
                            # 处理标准权限
                            if action in ['add', 'change', 'delete', 'view']:
                                try:
                                    perm = Permission.objects.get(
                                        codename=f'{action}_{model_name}',
                                        content_type=content_type
                                    )
                                    group.permissions.add(perm)
                                except Permission.DoesNotExist:
                                    self.stdout.write(self.style.WARNING(
                                        f'权限不存在: {action}_{model_name}'
                                    ))
                            # 处理自定义导入权限
                            elif action == 'import':
                                try:
                                    perm = Permission.objects.get(
                                        codename=f'import_{model_name}',
                                        content_type=content_type
                                    )
                                    group.permissions.add(perm)
                                    self.stdout.write(self.style.SUCCESS(
                                        f'添加导入权限: import_{model_name} 到组 {group_name}'
                                    ))
                                except Permission.DoesNotExist:
                                    # 创建自定义导入权限
                                    perm, created = Permission.objects.get_or_create(
                                        codename=f'import_{model_name}',
                                        name=f'Can import {model_name.replace("_", " ")}',
                                        content_type=content_type
                                    )
                                    group.permissions.add(perm)
                                    if created:
                                        self.stdout.write(self.style.SUCCESS(
                                            f'创建并添加导入权限: import_{model_name} 到组 {group_name}'
                                        ))
                                    else:
                                        self.stdout.write(self.style.WARNING(
                                            f'权限已存在但未找到: import_{model_name}'
                                        ))
                            # 处理自定义导出权限
                            elif action == 'export':
                                try:
                                    perm = Permission.objects.get(
                                        codename=f'export_{model_name}',
                                        content_type=content_type
                                    )
                                    group.permissions.add(perm)
                                except Permission.DoesNotExist:
                                    # 创建自定义导出权限
                                    perm, created = Permission.objects.get_or_create(
                                        codename=f'export_{model_name}',
                                        name=f'Can export {model_name}',
                                        content_type=content_type
                                    )
                                    group.permissions.add(perm)
                                    if created:
                                        self.stdout.write(self.style.SUCCESS(
                                            f'创建导出权限: export_{model_name}'
                                        ))
                    except Exception as e:
                        self.stdout.write(self.style.ERROR(
                            f'处理模型 {model_name} 时出错: {str(e)}'
                        ))

                # 添加全局自定义权限
                if 'export' in config['actions']:
                    perm, _ = Permission.objects.get_or_create(
                        codename='export_data',
                        name='Can export data',
                        content_type=ContentType.objects.get_for_model(SystemUser)
                    )
                    group.permissions.add(perm)

                if 'generate_report' in config['actions']:
                    perm, _ = Permission.objects.get_or_create(
                        codename='generate_report',
                        name='Can generate reports',
                        content_type=ContentType.objects.get_for_model(SystemUser)
                    )
                    group.permissions.add(perm)

            self.stdout.write(self.style.SUCCESS(
                f'组 {group_name} 权限更新完成: {group.permissions.count()} 项权限'
            ))

    # 只清除用户组与权限的对应关系，保留组和权限本身
    def clear_group_permissions(self):
        groups_cleared = 0
        permissions_removed = 0
        
        for group in Group.objects.all():
            original_count = group.permissions.count()
            group.permissions.clear()
            permissions_removed += original_count
            groups_cleared += 1
            self.stdout.write(f'已清除组 "{group.name}" 的 {original_count} 项权限')
        
        self.stdout.write(self.style.SUCCESS(
            f'权限清除完成：共处理 {groups_cleared} 个组，清除 {permissions_removed} 项权限分配'
        ))

    # 删除指定的用户组
    def remove_groups(self, group_names):
        for group_name in group_names:
            try:
                group = Group.objects.get(name=group_name)
                group.delete()
                self.stdout.write(self.style.SUCCESS(f'已删除组: {group_name}'))
            except Group.DoesNotExist:
                self.stdout.write(self.style.WARNING(f'组不存在: {group_name}'))

    # 删除指定组的特定权限
    def remove_specific_permissions(self, permission_specs):
        for spec in permission_specs:
            if ':' not in spec:
                self.stdout.write(self.style.ERROR(f'格式错误: {spec}，应为 group_name:permission_codename'))
                continue
                
            group_name, perm_codename = spec.split(':', 1)
            
            try:
                group = Group.objects.get(name=group_name)
                permission = Permission.objects.get(codename=perm_codename)
                
                if permission in group.permissions.all():
                    group.permissions.remove(permission)
                    self.stdout.write(self.style.SUCCESS(f'已从组 {group_name} 删除权限: {perm_codename}'))
                else:
                    self.stdout.write(self.style.WARNING(f'组 {group_name} 不包含权限: {perm_codename}'))
                    
            except Group.DoesNotExist:
                self.stdout.write(self.style.ERROR(f'组不存在: {group_name}'))
            except Permission.DoesNotExist:
                self.stdout.write(self.style.ERROR(f'权限不存在: {perm_codename}'))

    # 列出当前所有组权限（可选功能）
    def list_current_permissions(self):
        self.stdout.write('\n=== 当前权限配置 ===')
        for group in Group.objects.all():
            self.stdout.write(f'\n组: {group.name}')
            for perm in group.permissions.all():
                self.stdout.write(f'  - {perm.codename} ({perm.name})')