from common.utils.CacheManager import CacheManager
from django import forms
from django.http import Http404
from django.shortcuts import redirect
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import UserCreationForm, UserChangeForm, AdminPasswordChangeForm
from django.contrib.auth.models import Group
from ..models.SystemUserModel import SystemUser

class SystemUserCreationForm(UserCreationForm):
    # 重写表单字段，设置为必填
    email = forms.EmailField(required=True, label='邮箱地址')
    first_name = forms.CharField(required=True, label='名字', max_length=150)
    last_name = forms.CharField(required=True, label='姓氏', max_length=150)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # 过滤掉超级管理员选项
        if 'role' in self.fields:
            # 获取所有角色选项，排除超级管理员(SA)
            role_choices = [choice for choice in self.fields['role'].choices if choice[0] != 'SA']
            self.fields['role'].choices = role_choices

    class Meta:
        model = SystemUser
        fields = ('username', 'role', 'email', 'first_name', 'last_name')

class SystemUserChangeForm(UserChangeForm):
    # 重写表单字段，设置为必填
    last_name = forms.CharField(required=True, label='姓氏', max_length=150)
    first_name = forms.CharField(required=True, label='名字', max_length=150)
    email = forms.EmailField(required=True, label='邮箱地址')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # 保存原始角色值用于验证
        if self.instance and self.instance.pk:
            self.original_role = self.instance.role
            # 如果是修改现有用户，且该用户不是超级管理员，则过滤掉超级管理员选项
            if self.instance.role != 'SA':
                if 'role' in self.fields:
                    role_choices = [choice for choice in self.fields['role'].choices if choice[0] != 'SA']
                    self.fields['role'].choices = role_choices
        else:
            self.original_role = None
            # 新增用户时过滤掉超级管理员选项
            if 'role' in self.fields:
                role_choices = [choice for choice in self.fields['role'].choices if choice[0] != 'SA']
                self.fields['role'].choices = role_choices

    class Meta:
        model = SystemUser
        fields = '__all__'

class CustomAdminPasswordChangeForm(AdminPasswordChangeForm):
    def __init__(self, user, *args, **kwargs):
        super().__init__(user, *args, **kwargs)
        # 移除基于密码的验证字段（如果存在）
        if 'usable_password' in self.fields:
            del self.fields['usable_password']

class SystemUserAdmin(UserAdmin):
    # 使用自定义表单
    form = SystemUserChangeForm
    add_form = SystemUserCreationForm
    change_password_form = CustomAdminPasswordChangeForm

    # 定制字段显示
    list_display = ('username', 'role', 'last_name', 'first_name', 'mobile', 'email', 'is_active')
    list_filter = ('role',)

    # 修改用户时的字段集
    fieldsets = (
        ('用户信息',
         {'fields': (
             'username',
             'password',
             'role',
         )}
         ),
        ('个人信息',
         {'fields': (
             'last_name',
             'first_name',
             'gender',
             'birthday',
             'mobile',
             'email',
             'hire_date'
         )}
         ),
    )

    # 添加用户时的字段集
    add_fieldsets = (
        ('用户信息', {
            'classes': ('wide',),
            'fields': (
                'username',
                'role',
                'password1',
                'password2',
            ),
        }),
        ('个人信息', {
            'classes': ('wide',),
            'fields': (
                'last_name',
                'first_name',
                'gender',
                'birthday',
                'mobile',
                'email',
                'hire_date'
            ),
        }),
    )

    search_fields = ('username', 'last_name', 'first_name', 'mobile', 'email')
    ordering = ('id',)

    # 根据用户权限动态调整表单
    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)
        if obj is not None:  # 修改场景
            # 如果是当前登录用户，设置用户名和角色为只读
            if obj == request.user:
                if 'username' in form.base_fields:
                    # 设置用户名为只读（禁用交互）
                    form.base_fields['username'].widget.attrs['readonly'] = True
                if 'role' in form.base_fields:
                    # 设置选择框为只读状态（禁用交互）
                    form.base_fields['role'].widget.attrs['disabled'] = True
                    # 保持当前选中的值
                    form.base_fields['role'].initial = obj.role
            # 如果是超级管理员，进一步限制角色字段
            elif obj.role == 'SA':
                if 'role' in form.base_fields:
                    # 超级管理员的角色字段完全禁用
                    form.base_fields['role'].widget.attrs['disabled'] = True
                    form.base_fields['role'].widget.attrs['readonly'] = True
                    form.base_fields['role'].initial = 'SA'
        return form

    # 根据用户权限动态调整字段集
    def get_fieldsets(self, request, obj=None):
        if obj is not None:
            # 当前登录用户或超级管理员都不能修改角色
            if obj == request.user or obj.role == 'SA':
                fieldsets = (
                    ('用户信息',
                     {'fields': (
                         'username',
                         'password',
                         'role'
                     )}
                     ),
                    ('个人信息',
                     {'fields': (
                         'last_name',
                         'first_name',
                         'gender',
                         'birthday',
                         'mobile',
                         'email',
                         'hire_date'
                     )}
                     ),
                )
                return fieldsets
        return super().get_fieldsets(request, obj)

    # 禁止删除当前登录用户和超级管理员
    def has_delete_permission(self, request, obj=None):
        # 禁止删除当前登录用户
        if obj is not None and obj == request.user:
            return False
        # 禁止删除超级管理员
        if obj is not None and obj.role == 'SA':
            return False
        return super().has_delete_permission(request, obj)

    # 禁止添加超级管理员
    def has_add_permission(self, request):
        # 允许添加普通用户
        return super().has_add_permission(request)

    # 禁用自动日志记录
    def log_addition(self, request, object, message):
        # 禁用添加日志记录
        pass
    def log_change(self, request, object, message):
        # 禁用变更日志记录
        pass
    def log_deletion(self, request, object, object_repr):
        # 禁用删除日志记录
        pass

    # 重写模型保存逻辑
    def save_model(self, request, obj, form, change):
        # 检查是否试图创建或修改为超级管理员
        if (not change and obj.role == 'SA') or \
           (change and hasattr(form, 'original_role') and form.original_role != 'SA' and obj.role == 'SA'):
            messages.error(request, '操作被拒绝：不允许通过管理界面创建或变更超级管理员用户')
            return  # 不执行保存操作

        # 检查是否试图将超级管理员变更为其他角色
        if change and hasattr(form, 'original_role') and form.original_role == 'SA' and obj.role != 'SA':
            messages.error(request, '操作被拒绝：不允许通过管理界面将超级管理员变更为其他角色')
            return  # 不执行保存操作
            
        # 保存修改前的信息
        old_role = None
        old_user = None
        if change:
            old_user = SystemUser.objects.get(pk=obj.pk)
            old_role = old_user.role

        # 处理不同角色的权限设置（在保存前设置）
        role_name = obj.get_role_display()
        role_code = obj.role  # 角色缩略名
        if obj.role == 'CS':
            # 高考咨询师：不是工作人员
            obj.is_staff = False
            obj.is_superuser = False
            permission_msg = '已设置为非工作人员权限'
        elif obj.role == 'SA':
            # 超级管理员：拥有所有权限
            obj.is_staff = True
            obj.is_superuser = True
            permission_msg = '已授予超级用户权限'
        else:
            # 其他角色：是工作人员但非超级用户
            obj.is_staff = True
            obj.is_superuser = False
            permission_msg = '已设置为工作人员权限'

        # 清除相关缓存（保存前）
        if change and old_user:
            # 如果角色发生变化，清除旧的权限缓存
            if old_role != obj.role:
                old_user.clear_permission_cache()

        # 直接保存，不使用事务包裹，不记录日志
        try:
            # 先保存用户基本信息和权限设置
            super().save_model(request, obj, form, change)
            # 显示操作结果
            if change:
                if old_role != obj.role:
                    messages.success(
                        request, 
                        f'用户 "{obj.username}" 角色已从 "{old_user.get_role_display()}" '
                        f'更新为 "{role_name}"({role_code})，{permission_msg}'
                    )
                else:
                    messages.success(
                        request, 
                        f'用户 "{obj.username}" 已更新，{permission_msg}'
                    )
            else:
                messages.success(
                    request, 
                    f'用户 "{obj.username}" 已创建为 "{role_name}"({role_code})，{permission_msg}'
                )
        except Exception as e:
            messages.error(request, f'保存用户信息时出错：{e}')
            raise

        # 清除用户缓存（保存后）
        obj._clear_cache()
        
        # 清除用户列表缓存
        SystemUser.clear_list_cache()
        
        # 清除角色组缓存
        CacheManager.delete_pattern('ur:group:*')

        # 使用延迟执行处理组同步（在请求处理完成后）
        from django.db import connection
        connection.on_commit(lambda: self.delayed_group_sync(obj.id, role_code))

    # 延迟同步用户组到对应角色
    def delayed_group_sync(self, user_id, role_code):
        try:
            # 使用独立的数据库连接执行组同步
            user = SystemUser.objects.get(pk=user_id)
            try:
                group = Group.objects.get(name=role_code)
                # 清除并重新设置组关系
                user.groups.clear()
                user.groups.add(group)
                print(f"用户 {user.username} 已成功关联到组: {role_code}")
            except Group.DoesNotExist:
                print(f"警告: 角色组 '{role_code}' 不存在")
        except SystemUser.DoesNotExist:
            print(f"警告: 用户ID {user_id} 不存在")
        except Exception as e:
            print(f"组同步失败: {e}")

    # 重写密码更改方法，实现智能跳转
    def user_change_password(self, request, id, form_url=''):
        # 获取要修改密码的用户对象
        User = get_user_model()
        try:
            user = User.objects.get(pk=id)
        except User.DoesNotExist:
            raise Http404("用户不存在")

        # 判断是否是当前登录用户
        if user == request.user:
            # 当前用户：跳转到需要旧密码的修改密码页面
            password_change_url = '/control/password_change/'
            return redirect(password_change_url)
        else:
            # 其他用户：使用默认的管理员重置密码功能
            return super().user_change_password(request, id, form_url)

    # 删除用户时清除缓存
    def delete_model(self, request, obj):
        # 清除该用户的缓存
        if obj:
            obj._clear_cache()
            obj.clear_permission_cache()
        
        # 调用父类删除方法
        super().delete_model(request, obj)
        
        # 清除用户列表缓存
        SystemUser.clear_list_cache()
        
        # 清除角色组缓存
        CacheManager.delete_pattern('ur:group:*')

    class Media:
        css = {
            'all': ('admin/css/custom_admin.css',)
        }
        js = ('admin/js/custom_admin.js',)