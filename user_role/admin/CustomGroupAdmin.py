from common.utils.CacheManager import CacheManager
from django.contrib import admin

class CustomGroupAdmin(admin.ModelAdmin):
    # 添加组权限显示优化
    filter_horizontal = ('permissions',)
    list_display = ('name', 'permission_count')

    def permission_count(self, obj):
        return obj.permissions.count()
    permission_count.short_description = '权限数量'

    # 保存组时清除相关缓存
    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        
        # 清除组列表缓存
        cache_key = CacheManager.get_key('user_role', 'group', 'list')
        CacheManager.delete(cache_key)
        
        # 清除该组的缓存
        cache_key = CacheManager.get_key('user_role', 'group', f'id:{obj.id}')
        CacheManager.delete(cache_key)
        
        # 清除所有用户的权限缓存（因为组权限可能已变更）
        CacheManager.delete_pattern('ur:perm:*')

    # 删除组时清除相关缓存
    def delete_model(self, request, obj):
        # 清除组列表缓存
        cache_key = CacheManager.get_key('user_role', 'group', 'list')
        CacheManager.delete(cache_key)
        
        # 清除该组的缓存
        cache_key = CacheManager.get_key('user_role', 'group', f'id:{obj.id}')
        CacheManager.delete(cache_key)
        
        # 清除所有用户的权限缓存
        CacheManager.delete_pattern('ur:perm:*')
        
        super().delete_model(request, obj)