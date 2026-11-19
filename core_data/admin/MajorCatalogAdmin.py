from core_data.admin import BaseImportAdmin
from core_data.resources import MajorCatalogResource

class MajorCatalogAdmin(BaseImportAdmin):
    list_display = [
        'major_code',
        'education_level',
        'major_name',
        'major_category',
        'sub_category'
    ]
    list_filter = ('major_category', 'sub_category', 'education_level')
    search_fields = ['major_code','major_name','major_category','sub_category','education_level']
    resource_classes = [MajorCatalogResource]

    def get_readonly_fields(self, request, obj=None):
        if obj:
            readonly_fields = ['major_code']
        else:
            readonly_fields = []
        return readonly_fields