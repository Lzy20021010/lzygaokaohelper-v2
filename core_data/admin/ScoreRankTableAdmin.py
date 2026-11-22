from core_data.admin import BaseImportAdmin
from core_data.resources import ScoreRankTableResource
from core_data.filters import (
    SRProvinceFilter, SRYearFilter, SRExamTypeFilter, SRCandidateTypeFilter, SRBatchLineFilter,
)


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
    ordering = ['-admission_year', 'exam_type', 'candidate_type', '-score']
