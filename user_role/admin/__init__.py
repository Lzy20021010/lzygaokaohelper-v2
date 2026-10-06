from django.contrib import admin
from django.contrib.auth.models import Group
from .CustomGroupAdmin import CustomGroupAdmin
from .SystemUserAdmin import SystemUserAdmin
from ..models import *

# 后台模块注册
admin.site.unregister(Group)  # 取消注册默认
admin.site.register(Group, CustomGroupAdmin)
admin.site.register(SystemUser, SystemUserAdmin)
