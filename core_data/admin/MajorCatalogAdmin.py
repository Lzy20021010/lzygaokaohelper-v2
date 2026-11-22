from django import forms

from core_data.admin import BaseImportAdmin
from core_data.models import MajorCatalog
from core_data.resources import MajorCatalogResource
from core_data.filters import (
    MajorCatalogEducationLevelFilter,
    MajorCatalogCategoryFilter,
    MajorCatalogSubCategoryFilter,
)

class MajorCatalogAdminForm(forms.ModelForm):
    class Meta:
        model = MajorCatalog
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        field = self.fields.get('education_level')
        if field is None:
            return
        kept = [(value, label) for value, label in (field.choices or []) if value != '']
        if kept:
            field.choices = kept
            if not field.initial:
                field.initial = kept[0][0]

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
    form = MajorCatalogAdminForm

    def get_readonly_fields(self, request, obj=None):
        if obj:
            readonly_fields = ['major_code']
        else:
            readonly_fields = []
        return readonly_fields
