from core_data.admin import BaseImportAdmin
from core_data.resources import UniversityResource
from core_data.filters import (
    UniversityRegionFilter,
    UniversityRegionTypeFilter,
    UniversityCityTypeFilter,
)

class UniversityAdmin(BaseImportAdmin):
    list_display = [
        'school_code',
        'name',
        'school_nature',
        'education_level',
        'governing_body',
        'region',
        'city'
    ]
    list_filter = (
        'school_nature',
        'education_level',
        UniversityRegionFilter,
        UniversityRegionTypeFilter,
        UniversityCityTypeFilter,
    )
    search_fields = ['school_code','name','region','city']
    resource_classes = [UniversityResource]

    def get_readonly_fields(self, request, obj=None):
        if obj:
            readonly_fields = ['school_code']
        else:
            readonly_fields = []
        return readonly_fields