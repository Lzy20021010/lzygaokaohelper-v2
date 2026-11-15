import logging

from common.utils.CacheManager import CacheManager
from django.contrib import admin, messages
from django.http import HttpResponseRedirect
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from import_export.admin import ImportMixin

logger = logging.getLogger(__name__)

class ImportPermissionAdminMixin:
    """
    导入权限控制混入类
    自动处理导入权限与添加权限的分离
    """
    # 可在子类中覆盖此属性来自定义权限codename
    import_permission_codename = None

    # 获取导入权限的codename
    def get_import_permission_codename(self):
        if self.import_permission_codename:
            return self.import_permission_codename

        # 自动生成权限codename
        app_label = self.model._meta.app_label
        model_name = self.model._meta.model_name
        return f'{app_label}.import_{model_name}'

    # 检查导入权限 - 只检查专门的导入权限
    def has_import_permission(self, request):
        permission_codename = self.get_import_permission_codename()
        return request.user.has_perm(permission_codename)

    # 控制导入按钮的显示
    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}
        # 传递导入权限状态给模板
        extra_context['has_import_permission'] = self.has_import_permission(request)
        return super().changelist_view(request, extra_context)

# 使用示例基类
class BaseImportAdmin(ImportPermissionAdminMixin, ImportMixin, admin.ModelAdmin):
    """
    基础导入 Admin 类
    其他模型 Admin 可以直接继承此类
    
    内置缓存自动清除功能：
    1. save_model - 保存后自动清除该对象及相关列表缓存
    2. delete_model - 删除后自动清除该对象及相关列表缓存
    3. response_change - 修改操作后清除缓存
    4. response_delete - 删除操作后清除缓存
    """
    
    def save_model(self, request, obj, form, change):
        """
        保存对象时自动清除缓存
        
        Args:
            request: 请求对象
            obj: 被保存的模型实例
            form: 表单
            change: 是否为修改操作（True=修改，False=新增）
        """
        # 执行保存操作
        super().save_model(request, obj, form, change)
        
        # 自动清除缓存
        self._clear_object_cache(obj, change)

        # 导入操作成功保存一行 ⇒ 计算中间态按数据版本失效；失败只记日志、不阻断导入
        if getattr(self, 'is_import_action', False):
            try:
                CacheManager.bump_data_revision('admin_import_save')
            except Exception as e:
                logger.exception('数据版本号递增失败（save_model）：%s', e)
    
    def delete_model(self, request, obj):
        """
        删除对象时自动清除缓存
        
        Args:
            request: 请求对象
            obj: 被删除的模型实例
        """
        # 自动清除缓存
        self._clear_object_cache(obj, is_delete=True)
        
        # 执行删除操作
        super().delete_model(request, obj)
    
    def _clear_object_cache(self, obj, change=False, is_delete=False):
        """
        清除对象的缓存（调用模型的缓存清除方法）
        
        Args:
            obj: 模型实例
            change: 是否为修改操作
            is_delete: 是否为删除操作
        """
        # 检查模型是否有缓存清除方法
        if hasattr(obj, '_clear_cache'):
            try:
                obj._clear_cache()
            except Exception as e:
                # 缓存清除失败不影响主流程，仅记录日志
                print(f"警告：清除 {obj.__class__.__name__} 缓存失败：{e}")
        
        # 如果是导入操作（批量），清除整个模块的列表缓存
        if hasattr(self, 'is_import_action') and self.is_import_action:
            self._clear_module_list_cache(obj)
    
    def _clear_module_list_cache(self, obj):
        """
        清除模块级别的列表缓存
        
        Args:
            obj: 模型实例
        """
        app_label = obj._meta.app_label
        model_name = obj._meta.model_name
        
        # 根据模块和模型类型清除对应的列表缓存
        cache_patterns = {
            'core_data': {
                'university': 'cd:university:list:*',
                'admissioncode': 'cd:admissioncode:list:*',
                'admissionmajorcode': 'cd:admissionmajorcode:admission:*',
                'majorcatalog': 'cd:major:list:*',
                'admissiondata': 'cd:admissiondata:*',
            }
        }
        
        # 获取对应的缓存模式
        patterns = cache_patterns.get(app_label, {}).get(model_name, [])
        if patterns:
            if isinstance(patterns, str):
                patterns = [patterns]
            
            for pattern in patterns:
                try:
                    CacheManager.delete_pattern(pattern)
                except Exception as e:
                    print(f"警告：清除缓存模式 {pattern} 失败：{e}")
    
    def response_change(self, request, obj):
        """
        修改操作后的响应（额外确保缓存已清除）
        
        Args:
            request: 请求对象
            obj: 被修改的模型实例
            
        Returns:
            HTTP 响应对象
        """
        # 再次确保缓存已清除（双重保险）
        self._clear_object_cache(obj, change=True)
        
        return super().response_change(request, obj)
    
    def response_delete(self, request, obj_display, obj_id):
        """
        删除操作后的响应（额外确保缓存已清除）
        
        Args:
            request: 请求对象
            obj_display: 被删除对象的显示名称
            obj_id: 被删除对象的 ID
            
        Returns:
            HTTP 响应对象
        """
        # 尝试获取对象并清除缓存（如果还能访问的话）
        try:
            # 对于某些模型，可能还能通过 ID 获取到已删除对象的元数据
            if hasattr(self.model, 'objects'):
                obj = self.model.objects.filter(pk=obj_id).first()
                if obj:
                    self._clear_object_cache(obj, is_delete=True)
        except Exception:
            pass
        
        return super().response_delete(request, obj_display, obj_id)
    
    def response_action(self, request, queryset):
        """
        批量动作后的响应（清除批量操作影响的缓存）
        
        Args:
            request: 请求对象
            queryset: 被操作的数据集
            
        Returns:
            HTTP 响应对象
        """
        # 标记为导入/批量操作
        original_is_import_action = getattr(self, 'is_import_action', False)
        self.is_import_action = True
        
        try:
            # 清除模块级别的列表缓存
            if queryset.exists():
                # 获取第一个对象用于判断模型类型
                first_obj = queryset.first()
                self._clear_module_list_cache(first_obj)
        finally:
            # 恢复原始状态
            self.is_import_action = original_is_import_action
        
        return super().response_action(request, queryset)
    
    # 为 import-export  mixin 提供钩子
    def process_result(self, result, request):
        """
        import-export 处理完成后的钩子
        
        Args:
            result: 导入结果
            request: 请求对象
        """
        # 标记为导入操作
        original_is_import_action = getattr(self, 'is_import_action', False)
        self.is_import_action = True
        
        try:
            # 清除整个模块的列表缓存
            self._clear_module_list_cache(self.model())
        finally:
            # 恢复原始状态
            self.is_import_action = original_is_import_action
        
        # 处理导入结果并显示消息
        if result.has_errors():
            self.message_user(
                request,
                _("导入失败，共有 {} 行错误").format(result.total_rows),
                level=messages.ERROR,
            )
        elif result.has_validation_errors():
            self.message_user(
                request,
                _("导入失败，共有 {} 行验证错误").format(len(result.invalid_instances)),
                level=messages.ERROR,
            )
        else:
            # 导入成功 ⇒ 计算中间态按数据版本失效；失败只记日志、不阻断导入
            try:
                CacheManager.bump_data_revision('admin_import')
            except Exception as e:
                logger.exception('数据版本号递增失败（process_result）：%s', e)
            self.message_user(
                request,
                _("成功导入 {} 行数据").format(result.total_rows),
                level=messages.SUCCESS,
            )

        return HttpResponseRedirect(reverse(f'admin:{self.model._meta.app_label}_{self.model._meta.model_name}_changelist'))