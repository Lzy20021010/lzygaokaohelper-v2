from django import forms

from core_data.admin import BaseImportAdmin
from core_data.filters import MGExamTypeFilter, MGProvinceFilter, MGSubjectFilter, MGYearFilter
from core_data.models import AdmissionCode, AdmissionMajorGroup
from core_data.models.AdmissionMajorGroupModel import RESELECT_SUBJECT_CHOICES, split_subjects, subject_display
from core_data.resources import AdmissionMajorGroupResource


class AdmissionMajorGroupAdminForm(forms.ModelForm):
    subject_requirement = forms.MultipleChoiceField(
        label="再选科目",
        choices=RESELECT_SUBJECT_CHOICES,
        required=False,
        widget=forms.CheckboxSelectMultiple,
    )

    class Meta:
        model = AdmissionMajorGroup
        fields = ['admission_code', 'group_code', 'candidate_type', 'subject_requirement', 'group_remark']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # 招生院校（项目）候选：仅普通高考且含本科批的项目
        self.fields['admission_code'].queryset = (
            AdmissionCode.objects
            .filter(exam_type='GK', batch__regex=r'(^|,)BK(,|$)')
            .order_by('admission_year', 'project_code')
        )
        self.fields['candidate_type'].choices = AdmissionMajorGroup.CANDIDATE_TYPE_CHOICES
        if self.instance and self.instance.pk:
            self.initial['subject_requirement'] = split_subjects(self.instance.subject_requirement)

    def clean_subject_requirement(self):
        subjects = split_subjects(self.cleaned_data.get('subject_requirement') or [])
        if len(subjects) > 2:
            raise forms.ValidationError('再选科目最多选择两项')
        return ','.join(subjects)


class AdmissionMajorGroupAdmin(BaseImportAdmin):
    list_display = [
        'province_display',
        'admission_year_display',
        'exam_type_display',
        'candidate_type',
        'project_name_display',
        'group_code',
        'subject_requirement_display',
        'group_remark',
    ]
    list_filter = [
        MGProvinceFilter,
        MGYearFilter,
        MGExamTypeFilter,
        MGSubjectFilter,
    ]
    search_fields = ['group_code', 'admission_code__project_name', 'admission_code__project_code']
    raw_id_fields = ['admission_code']
    form = AdmissionMajorGroupAdminForm
    resource_classes = [AdmissionMajorGroupResource]

    def province_display(self, obj):
        return obj.admission_code.get_province_display() if obj.admission_code_id else '-'
    province_display.short_description = '招生省份'

    def admission_year_display(self, obj):
        return obj.admission_code.admission_year if obj.admission_code_id else '-'
    admission_year_display.short_description = '招生年份'

    def exam_type_display(self, obj):
        return obj.admission_code.get_exam_type_display() if obj.admission_code_id else '-'
    exam_type_display.short_description = '考试类型'

    def project_name_display(self, obj):
        return obj.admission_code.project_name if obj.admission_code_id else '-'
    project_name_display.short_description = '招生院校（项目）名称'

    def subject_requirement_display(self, obj):
        return subject_display(obj.subject_requirement) or '-'
    subject_requirement_display.short_description = '再选科目'
