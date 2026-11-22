from import_export import resources
from import_export.fields import Field
from import_export.widgets import ForeignKeyWidget
from core_data.models import AdmissionMajorGroup, AdmissionCode, University
from common.province import normalize_province
from core_data.resources.AdmissionCodeResource import PROVINCE_CODE_MAP, _resolve_batch
from core_data.models.AdmissionMajorGroupModel import RESELECT_SUBJECT_ORDER, split_subjects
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

    admission_year = Field(column_name='招生年份')
    exam_type = Field(column_name='考试类型')
    project_code = Field(column_name='招生项目代码')
    university_name = Field(column_name='招生院校')
    candidate_type = Field(attribute='candidate_type', column_name='考生类别')
    admission_code = Field(attribute='admission_code', column_name='admission_code',
                           widget=ForeignKeyWidget(AdmissionCode, 'id'))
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
            'candidate_type',
            'admission_code',
            'group_code',
            'subject_requirement',
            'group_remark',
        )
        import_order = fields
        exclude = ['id']
        import_id_fields = ['admission_code', 'candidate_type', 'group_code']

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
        # 考生类别：中文 → 码
        candidate_raw = (row.get('考生类别') or '').strip()
        candidate_map = {'物理组': 'WL', '历史组': 'LS'}
        candidate_code = candidate_map.get(candidate_raw, candidate_raw.upper())
        if candidate_code not in ('WL', 'LS'):
            raise ValueError('考生类别须为「物理组」或「历史组」')
        row['考生类别'] = candidate_code

        # 招生项目定位：普通高考 + 含本科批
        if row['考试类型'] != 'GK':
            raise ValueError('专业组只在普通高考（GK）项目下设置')
        admission_code = (
            AdmissionCode.objects
            .filter(admission_year=admission_year, exam_type='GK', university=university,
                    project_code=project_code, province=province)
            .filter(batch__regex=r'(^|,)BK(,|$)')
            .first()
        )
        if admission_code is None:
            raise ValueError('找不到普通高考且含本科批的招生项目：%s／%s／%s'
                             % (admission_year, project_code, province))
        row['admission_code'] = admission_code.id

        # 专业组代号：按省份补零到规定位数（福建3位、江苏2位）
        raw_code = str(row.get('专业组代号') or '').strip()
        if not raw_code.isdigit():
            raise ValueError('专业组代号必须为数字')
        width = 3 if province == 'FJ' else (2 if province == 'JS' else None)
        if width is None:
            raise ValueError('未知招生省份，无法确定专业组代号位数')
        if len(raw_code) > width:
            raise ValueError('专业组代号超出位数：%s 省要求 %d 位' % (province, width))
        row['专业组代号'] = raw_code.zfill(width)

        # 再选科目：分隔符统一 + 固定序
        subjects = split_subjects(row.get('再选科目'))
        if not subjects:
            raise ValueError('再选科目不能为空')
        illegal = [s for s in subjects if s not in RESELECT_SUBJECT_ORDER]
        if illegal:
            raise ValueError('再选科目取值非法：%s' % '、'.join(illegal))
        row['再选科目'] = ','.join(subjects)
        return row
