from core_data.admin import BaseImportAdmin
from core_data.resources import UniversityResource
from core_data.filters import (
    UniversitySchoolNatureFilterEx,
    UniversityEducationLevelFilterEx,
    UniversityGoverningBodyFilter,
    UniversityRegionFilterEx,
    UniversityRegionTypeFilterEx,
    UniversityCityFilter,
    UniversityCityTypeFilterEx,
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
        UniversitySchoolNatureFilterEx,
        UniversityEducationLevelFilterEx,
        UniversityGoverningBodyFilter,
        UniversityRegionFilterEx,
        UniversityRegionTypeFilterEx,
        UniversityCityFilter,
        UniversityCityTypeFilterEx,
    )
    search_fields = ['school_code','name','region','city']
    resource_classes = [UniversityResource]

    def get_readonly_fields(self, request, obj=None):
        if obj:
            readonly_fields = ['school_code']
        else:
            readonly_fields = []
        return readonly_fields