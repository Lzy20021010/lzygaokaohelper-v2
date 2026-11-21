from django.contrib import admin
from .BaseImportAdmin import BaseImportAdmin
from .UniversityAdmin import UniversityAdmin
from .MajorCatalogAdmin import MajorCatalogAdmin
from .AdmissionCodeAdmin import AdmissionCodeAdmin
from .AdmissionMajorCodeAdmin import AdmissionMajorCodeAdmin
from .AdmissionMajorGroupAdmin import AdmissionMajorGroupAdmin
from .AdmissionDataAdmin import AdmissionDataAdmin
from .ScoreRankTableAdmin import ScoreRankTableAdmin
from ..models import *

# 站点名称
admin.site.site_header = 'Lzy高招咨询业务智能平台'
admin.site.site_title = 'Lzy高招咨询业务智能平台'
admin.site.index_title = '数据管理后台'

# 后台模块注册
admin.site.register(University,UniversityAdmin)
admin.site.register(MajorCatalog,MajorCatalogAdmin)
admin.site.register(AdmissionCode,AdmissionCodeAdmin)
admin.site.register(AdmissionMajorCode,AdmissionMajorCodeAdmin)
admin.site.register(AdmissionMajorGroup,AdmissionMajorGroupAdmin)
admin.site.register(AdmissionData, AdmissionDataAdmin)
admin.site.register(ScoreRankTable,ScoreRankTableAdmin)