from core_data.admin import BaseImportAdmin
from core_data.resources import AdmissionDataResource
from core_data.filters import *
from core_data.models.AdmissionCodeModel import BATCH_CHOICES
from core_data.models.AdmissionMajorGroupModel import subject_display

class AdmissionDataAdmin(BaseImportAdmin):
    # 定义显示字段
    list_display = [
        'province_display',
        'admission_year_display',
        'exam_type_display',
        'candidate_type_display',
        'batch_display',
        'project_name_display',
        'major_group_display',
        'subject_requirement_display',
        'major_name_display',
        'major_direction_display',
        'target_region_display',
        'planned_enrollment',
        'lowest_score',
        'admission_rank',
    ]

    # 定义过滤器
    list_filter = [
        ADProvinceFilter,
        ADYearFilter,
        ADExamTypeFilter,
        ADCandidateTypeFilter,
        ADBatchFilter,
        ADMajorGroupCodeFilter,
        ADSubjectRequirementFilter,
        ADUniversitySchoolNatureFilter,
        ADUniversityEducationLevelFilter,
        ADUniversityRegionFilter,
        ADUniversityRegionTypeFilter,
        ADUniversityCityTypeFilter,
        ADMajorCategoryFilter,
        ADSubCategoryFilter,
    ]

    # 定义搜索字段
    search_fields = [
        'admission_major__candidate_type',
        'admission_major__admission_code__project_name',
        'admission_major__major__major_name',
        'admission_major__major_direction',
        'admission_major__target_region',
        'admission_major__admission_code__project_code',
        'admission_major__major_code'
    ]

    # 定义关联字段
    raw_id_fields = ['admission_major']
    resource_classes = [AdmissionDataResource]

    # 自定义排序规则
    def get_ordering(self, request):
        return [
            'admission_major__admission_code__admission_year',
            'admission_major__admission_code__exam_type',
            '-admission_major__candidate_type',
            '-lowest_score',
            '-highest_score',
            '-average_score',
            'admission_major__admission_code__project_code',
            'admission_major__major_code'
        ]

    # 定义显示字段的方法
    def province_display(self, obj):
        return obj.admission_major.admission_code.get_province_display() if obj and obj.admission_major and obj.admission_major.admission_code else "-"
    province_display.short_description = '招生省份'

    def admission_year_display(self, obj):
        return obj.admission_major.admission_code.admission_year
    admission_year_display.short_description = '招生年份'

    def exam_type_display(self, obj):
        return obj.admission_major.admission_code.get_exam_type_display()
    exam_type_display.short_description = '考试类型'

    def candidate_type_display(self, obj):
        choices = obj.admission_major.get_candidate_type_choices()
        choice_dict = dict(choices)
        return choice_dict.get(obj.admission_major.candidate_type, "未知类别")
    candidate_type_display.short_description = '考生类别'

    def batch_display(self, obj):
        if not obj or not obj.admission_major_id:
            return '-'
        code = obj.admission_major.batch
        return dict(BATCH_CHOICES).get(code, code or '-')
    batch_display.short_description = '招生批次'

    def project_name_display(self, obj):
        return obj.admission_major.admission_code.project_name
    project_name_display.short_description = '招生院校（项目）名称'

    def major_group_display(self, obj):
        if obj and obj.admission_major_id and obj.admission_major.major_group_id:
            return obj.admission_major.major_group.group_code
        return '-'
    major_group_display.short_description = '专业组代号'

    def subject_requirement_display(self, obj):
        if obj and obj.admission_major_id and obj.admission_major.major_group_id:
            return subject_display(obj.admission_major.major_group.subject_requirement) or '-'
        return '-'
    subject_requirement_display.short_description = '再选科目'

    def major_name_display(self, obj):
        return obj.admission_major.major.major_name if obj.admission_major and obj.admission_major.major else "未指定"
    major_name_display.short_description = '专业名称'

    def major_direction_display(self, obj):
        return obj.admission_major.major_direction if obj.admission_major else "未指定"
    major_direction_display.short_description = '专业方向'

    def target_region_display(self, obj):
        return obj.admission_major.target_region if obj.admission_major else "未指定"
    target_region_display.short_description = '面向地区'