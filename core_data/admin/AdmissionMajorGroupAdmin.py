from core_data.admin import BaseImportAdmin
from core_data.resources import AdmissionMajorGroupResource


class AdmissionMajorGroupAdmin(BaseImportAdmin):
    list_display = ['id', 'admission_code', 'group_code', 'subject_requirement', 'group_remark']
    list_filter = [
        'admission_code__admission_year',
        'admission_code__exam_type',
        'admission_code__province',
    ]
    search_fields = ['group_code', 'admission_code__project_name', 'admission_code__project_code']
    raw_id_fields = ['admission_code']
    resource_classes = [AdmissionMajorGroupResource]
