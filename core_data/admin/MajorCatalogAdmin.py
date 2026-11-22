from core_data.admin import BaseImportAdmin
from core_data.resources import MajorCatalogResource
from core_data.filters import (
    MajorCatalogEducationLevelFilter,
    MajorCatalogCategoryFilter,
    MajorCatalogSubCategoryFilter,
)

class MajorCatalogAdmin(BaseImportAdmin):
    list_display = [
        'education_level',
        'major_category',
        'sub_category',
        'major_code',
        'major_name'
    ]
    list_filter = [
        MajorCatalogEducationLevelFilter,
        MajorCatalogCategoryFilter,
        MajorCatalogSubCategoryFilter,
    ]
    search_fields = ['major_code','major_name','major_category','sub_category','education_level']
    resource_classes = [MajorCatalogResource]

    def get_readonly_fields(self, request, obj=None):
        if obj:
            readonly_fields = ['major_code']
        else:
            readonly_fields = []
        return readonly_fields
