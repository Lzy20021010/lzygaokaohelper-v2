"""招生院校（项目）专业组库筛选器（BE-W22-03）。"""
from common.province import PROVINCE_CHOICES
from core_data.filters.AdmissionCodeFilters import AC_EXAM_TYPE_CHOICES
from core_data.filters.CascadingFilter import CascadingFilter
from core_data.models.AdmissionMajorGroupModel import RESELECT_SUBJECT_ORDER, SUBJECT_LABEL, split_subjects


class MGProvinceFilter(CascadingFilter):
    title = '招生省份'
    parameter_name = 'province'
    field = 'admission_code__province'
    static_choices = PROVINCE_CHOICES


class MGYearFilter(CascadingFilter):
    title = '招生年份'
    parameter_name = 'admission_year'
    field = 'admission_code__admission_year'


class MGExamTypeFilter(CascadingFilter):
    title = '考试类型'
    parameter_name = 'exam_type'
    field = 'admission_code__exam_type'
    static_choices = AC_EXAM_TYPE_CHOICES


class MGSubjectFilter(CascadingFilter):
    """再选科目为多选存储（'CH,BI'），按科目成员判定。"""
    title = '再选科目'
    parameter_name = 'subject_requirement'
    field = 'subject_requirement'

    def lookups(self, request, model_admin):
        present = set()
        values = self._other_filters_qs(request, model_admin) \
            .values_list('subject_requirement', flat=True).distinct()
        for value in values:
            present.update(split_subjects(value))
        return [(code, SUBJECT_LABEL.get(code, code)) for code in RESELECT_SUBJECT_ORDER if code in present]

    def queryset(self, request, queryset):
        value = (self.value() or '').strip()
        if not value:
            return queryset
        return queryset.filter(subject_requirement__contains=value)
