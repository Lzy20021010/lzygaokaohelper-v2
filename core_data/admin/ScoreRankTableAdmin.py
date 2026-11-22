from django import forms
from django.templatetags.static import static

from core_data.admin import BaseImportAdmin
from core_data.models import ScoreRankTable
from core_data.resources import ScoreRankTableResource
from core_data.filters import (
    SRProvinceFilter, SRYearFilter, SRExamTypeFilter, SRCandidateTypeFilter, SRBatchLineFilter,
)


class ScoreRankTableAdminForm(forms.ModelForm):
    """一分一段表单：考试类型/考生类别去空选项，江苏时考试类型只留普通高考。"""

    class Meta:
        model = ScoreRankTable
        fields = '__all__'

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('exam_type', 'candidate_type'):
            field = self.fields.get(name)
            if field is None:
                continue
            kept = [(value, label) for value, label in (field.choices or []) if value != '']
            if kept:
                field.choices = kept
                if not field.initial:
                    field.initial = kept[0][0]
        province = (
            (self.data.get('province') if self.is_bound else None)
            or self.initial.get('province')
            or getattr(self.instance, 'province', '')
        )
        if (province or '').strip().upper() == 'JS' and 'exam_type' in self.fields:
            kept = [(v, label) for v, label in self.fields['exam_type'].choices if v == 'GK']
            if kept:
                self.fields['exam_type'].choices = kept
                self.fields['exam_type'].initial = 'GK'

class ScoreRankTableAdmin(BaseImportAdmin):
    list_display = [
        'province',
        'admission_year',
        'exam_type',
        'candidate_type',
        'score',
        'count',
        'cumulative',
        'batch_line',
    ]
    list_filter = [
        SRProvinceFilter,
        SRYearFilter,
        SRExamTypeFilter,
        SRCandidateTypeFilter,
        SRBatchLineFilter,
    ]
    search_fields = ['province', 'exam_type', 'candidate_type', 'admission_year']
    resource_classes = [ScoreRankTableResource]
    import_permission_codename = 'core_data.change_scoreranktable'
    form = ScoreRankTableAdminForm

    class Media:
        js = [static('admin/js/jiangsu_rules.js')]

    ordering = ['-admission_year', 'exam_type', 'candidate_type', '-score']
