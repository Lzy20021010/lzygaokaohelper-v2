from import_export import resources
from import_export.fields import Field
from import_export.widgets import ForeignKeyWidget
from core_data.models import AdmissionMajorGroup, AdmissionCode, University
from common.province import normalize_province
from core_data.resources.AdmissionCodeResource import PROVINCE_CODE_MAP, _resolve_batch
import logging

logger = logging.getLogger(__name__)


class AdmissionMajorGroupResource(resources.ModelResource):
    """专业组导入资源（BE-W21-52）。

    通过 招生年份/考试类型/招生项目代码/招生院校（+省份、批次）定位 AdmissionCode，
    再按 (admission_code, group_code) 唯一键写入专业组。
    """

    FIELD_MAPPINGS = {
        '考试类型': {
            '普通高考': 'GK',
            '高职分类考试': 'VE',
        }
    }

    # 仅用于定位 AdmissionCode 的自定义列（不落库）
    admission_year = Field(column_name='招生年份')
    exam_type = Field(column_name='考试类型')
    project_code = Field(column_name='招生项目代码')
    university_name = Field(column_name='招生院校')

    admission_code = Field(
        attribute='admission_code', column_name='admission_code',
        widget=ForeignKeyWidget(AdmissionCode, 'id')
    )
    group_code = Field(attribute='group_code', column_name='专业组代号')
    subject_requirement = Field(attribute='subject_requirement', column_name='再选科目')
    group_remark = Field(attribute='group_remark', column_name='专业组备注')

    class Meta:
        model = AdmissionMajorGroup
        fields = (
            'admission_year',
            'exam_type',
            'project_code',
            'university_name',
            'admission_code',
            'group_code',
            'subject_requirement',
            'group_remark',
        )
        import_order = fields
        exclude = ['id']
        import_id_fields = ['admission_code', 'group_code']

    def before_import_row(self, row, **kwargs):
        admission_year = row.get('招生年份')
        exam_type = row.get('考试类型')
        project_code = row.get('招生项目代码')
        university_name = row.get('招生院校')
        project_name = row.get('招生项目名称')
        if not all([admission_year, exam_type, project_code, university_name]):
            raise ValueError("缺少必要的字段：招生年份、考试类型、招生项目代码、招生院校")

        for field_name, mapping in self.FIELD_MAPPINGS.items():
            if field_name in row:
                row[field_name] = mapping.get(row[field_name], row[field_name])

        university = University.objects.filter(name=university_name).first()
        if university is None:
            raise ValueError(f"院校不存在，请先在院校库维护：{university_name}")

        province_raw = (row.get('招生省份') or '').strip()
        province = normalize_province(PROVINCE_CODE_MAP.get(province_raw, province_raw)) or 'FJ'
        batch = _resolve_batch(row, row.get('考试类型'), province)
        admission_code, created = AdmissionCode.objects.get_or_create(
            admission_year=admission_year,
            exam_type=row['考试类型'],
            university=university,
            project_code=project_code,
            province=province,
            batch=batch,
            defaults={'project_name': project_name or ''}
        )
        logger.info(f"{'创建' if created else '找到'} AdmissionCode: ID={admission_code.id}")
        row['admission_code'] = admission_code.id
        return row
