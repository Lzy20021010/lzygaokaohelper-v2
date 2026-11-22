"""一分一段表筛选器（BE-W22-03）。"""
from common.province import PROVINCE_CHOICES
from core_data.filters.CascadingFilter import CascadingFilter
from core_data.models import ScoreRankTable

BATCH_LINE_CHOICES = ScoreRankTable.BATCH_LINE_CHOICES
EXAM_TYPE_CHOICES = ScoreRankTable.EXAM_TYPE_CHOICES
CANDIDATE_TYPE_CHOICES = ScoreRankTable.CANDIDATE_TYPE_CHOICES



class SRProvinceFilter(CascadingFilter):
    title = '招生省份'
    parameter_name = 'province'
    field = 'province'
    static_choices = PROVINCE_CHOICES


class SRYearFilter(CascadingFilter):
    title = '招生年份'
    parameter_name = 'admission_year'
    field = 'admission_year'


class SRExamTypeFilter(CascadingFilter):
    title = '考试类型'
    parameter_name = 'exam_type'
    field = 'exam_type'
    static_choices = tuple(EXAM_TYPE_CHOICES)


class SRCandidateTypeFilter(CascadingFilter):
    title = '考生类别'
    parameter_name = 'candidate_type'
    field = 'candidate_type'
    static_choices = tuple(CANDIDATE_TYPE_CHOICES)

class SRBatchLineFilter(CascadingFilter):
    """批次线标记：库内一律两字母缩略名（NB／BK／ZK）。"""
    title = '批次线标记'
    parameter_name = 'batch_line'
    field = 'batch_line'

    def lookups(self, request, model_admin):
        present = set(self._other_filters_qs(request, model_admin)
                      .values_list('batch_line', flat=True).distinct())
        return [(code, label) for code, label in BATCH_LINE_CHOICES if code in present]

    def queryset(self, request, queryset):
        value = (self.value() or '').strip()
        if not value:
            return queryset
        return queryset.filter(batch_line=value)
