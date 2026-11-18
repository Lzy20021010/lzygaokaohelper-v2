from core_data.admin import BaseImportAdmin
from core_data.resources import ScoreRankTableResource


class ScoreRankTableAdmin(BaseImportAdmin):
    list_display = [
        'province',
        'exam_type',
        'candidate_type',
        'admission_year',
        'score',
        'count',
        'cumulative',
        'batch_line',
        'source',
    ]
    list_filter = ['province', 'exam_type', 'candidate_type', 'admission_year', 'batch_line', 'source']
    search_fields = ['province', 'exam_type', 'candidate_type']
    resource_classes = [ScoreRankTableResource]
    import_permission_codename = 'core_data.change_scoreranktable'
    ordering = ['-admission_year', 'exam_type', 'candidate_type', '-score']
