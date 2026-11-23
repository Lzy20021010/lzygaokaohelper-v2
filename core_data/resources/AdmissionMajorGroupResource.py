from import_export import resources
from import_export.fields import Field
from import_export.widgets import ForeignKeyWidget
from core_data.models import AdmissionMajorGroup, AdmissionCode
from common.province import normalize_province
from core_data.resources.AdmissionCodeResource import PROVINCE_CODE_MAP
from core_data.models.AdmissionCodeModel import split_batches
from core_data.models.AdmissionMajorGroupModel import (
    SUBJECT_CODE, SUBJECT_LABEL, raw_subject_tokens,
    split_subjects, subjects_from_fujian_group_code,
)
import logging

logger = logging.getLogger(__name__)


class AdmissionMajorGroupResource(resources.ModelResource):
    """专业组导入资源（BE-W21-52）。

    通过 招生年份/考试类型/招生项目代码（+admission_code 或省份兜底）定位 AdmissionCode，
    再按 (admission_code, candidate_type, group_code) 唯一键写入专业组。
    """

    FIELD_MAPPINGS = {
        '考试类型': {
            '普通高考': 'GK',
            '高职分类考试': 'VE',
        }
    }

    admission_year = Field(column_name='招生年份')
    exam_type = Field(column_name='考试类型')
    candidate_type = Field(attribute='candidate_type', column_name='考生类别')
    project_code = Field(column_name='招生项目代码')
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
            'candidate_type',
            'project_code',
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
        if not all([admission_year, exam_type, project_code]):
            raise ValueError("缺少必要的字段：招生年份、考试类型、招生项目代码")

        for field_name, mapping in self.FIELD_MAPPINGS.items():
            if field_name in row:
                row[field_name] = mapping.get(row[field_name], row[field_name])

        if row['考试类型'] != 'GK':
            raise ValueError('专业组只在普通高考（GK）项目下设置')

        # 招生项目定位：优先用 admission_code 列给定的项目 id，否则按年份+项目代码唯一命中
        admission_code = None
        raw_ac = str(row.get('admission_code') or '').strip()
        if raw_ac:
            if not raw_ac.isdigit():
                raise ValueError('admission_code 必须为招生项目的数字 id')
            admission_code = AdmissionCode.objects.filter(pk=int(raw_ac)).first()
            if admission_code is None:
                raise ValueError('admission_code=%s 对应的招生项目不存在' % raw_ac)
            if admission_code.exam_type != 'GK' or 'BK' not in split_batches(admission_code.batch):
                raise ValueError('admission_code=%s 不是普通高考且含本科批的项目' % raw_ac)
        if admission_code is None:
            qs = (AdmissionCode.objects
                  .filter(admission_year=admission_year, exam_type='GK', project_code=project_code)
                  .filter(batch__regex=r'(^|,)BK(,|$)'))
            province_raw = (row.get('招生省份') or '').strip()
            if province_raw:
                province = normalize_province(PROVINCE_CODE_MAP.get(province_raw, province_raw))
                qs = qs.filter(province=province)
            if qs.count() != 1:
                raise ValueError(
                    '无法唯一定位招生项目（年份 %s／项目代码 %s 命中 %d 条），请在 admission_code 列填写项目 id'
                    % (admission_year, project_code, qs.count()))
            admission_code = qs.first()
        row['admission_code'] = admission_code.id

        # 考生类别：中文 → 码
        candidate_raw = (row.get('考生类别') or '').strip()
        candidate_map = {'物理组': 'WL', '历史组': 'LS'}
        candidate_code = candidate_map.get(candidate_raw, candidate_raw.upper())
        if candidate_code not in ('WL', 'LS'):
            raise ValueError('考生类别须为「物理组」或「历史组」')
        row['考生类别'] = candidate_code

        # 专业组代号：按项目所属省份补零到规定位数（福建3位、江苏2位）
        # 代号始终是字符串：str() 读入 + zfill 补零；江苏2位、福建3位。
        # 禁 int() 转换、禁改 IntegerField，否则 '01'/'001' 的前导零会丢失。
        province = admission_code.province
        raw_code = str(row.get('专业组代号') or '').strip()
        if not raw_code.isdigit():
            raise ValueError('专业组代号必须为数字')
        width = 3 if province == 'FJ' else (2 if province == 'JS' else None)
        if width is None:
            raise ValueError('未知招生省份，无法确定专业组代号位数')
        if len(raw_code) > width:
            raise ValueError('专业组代号超出位数：%s 省要求 %d 位' % (province, width))
        row['专业组代号'] = raw_code.zfill(width)

        # 再选科目：允许空；福建代号命中映射时自动识别；非空最多两项；存缩略名串
        tokens = raw_subject_tokens(row.get('再选科目'))
        illegal = [t for t in tokens if t not in SUBJECT_CODE and t.upper() not in SUBJECT_LABEL]
        if illegal:
            raise ValueError('再选科目取值非法：%s' % '、'.join(illegal))
        subjects = split_subjects(row.get('再选科目'))
        auto = subjects_from_fujian_group_code(province, row['专业组代号'])
        if auto is not None:
            subjects = split_subjects(auto)
        if len(subjects) > 2:
            raise ValueError('再选科目最多选择两项')
        row['再选科目'] = ','.join(subjects)
        return row
