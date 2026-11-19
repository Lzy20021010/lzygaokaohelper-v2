from import_export import resources, widgets
from import_export.fields import Field
from core_data.models import AdmissionCode, University
from common.province import normalize_province

PROVINCE_CODE_MAP = {'福建': 'FJ', '江苏': 'JS'}
BATCH_CODE_MAP = {'本科批': 'BK', '专科批': 'ZK', '专科提前批': 'ZT'}


def _resolve_batch(row, exam_type, province):
    """批次缺省解析：VE 只设专科批可推导；GK 必填，缺则拒绝。"""
    batch = (row.get('招生批次') or '').strip()
    if batch:
        code = BATCH_CODE_MAP.get(batch, batch)
        if code == 'ZT' and province != 'FJ':
            raise ValueError('专科提前批仅在福建省设置，其他省份不接受该批次值')
        return code
    if (exam_type or '').strip() == 'VE':
        return 'ZK'
    raise ValueError(
        '缺少招生批次：普通高考（GK）项目必须显式给出「本科批」「专科批」或「专科提前批」，'
        '不做猜测（本科批与专科批共用院校代码）')

class AdmissionCodeResource(resources.ModelResource):
    # 自定义字段，用于接收导入数据中的中文列名
    admission_year = Field(attribute='admission_year', column_name='招生年份')
    exam_type = Field(attribute='exam_type', column_name='考试类型')
    province = Field(attribute='province', column_name='招生省份')
    batch = Field(attribute='batch', column_name='招生批次')
    university = Field(attribute='university', column_name='招生院校', widget=widgets.ForeignKeyWidget(University, 'name'))
    project_code = Field(attribute='project_code', column_name='招生项目代码')
    project_name = Field(attribute='project_name', column_name='招生项目名称')

    class Meta:
        model = AdmissionCode
        # 定义导入顺序
        fields = (
            'admission_year',
            'exam_type',
            'province',
            'batch',
            'university',
            'project_code',
            'project_name'
        )
        import_order = fields
        exclude = ['id']
        import_id_fields = []

    # 统一映射规则
    FIELD_MAPPINGS = {
        '考试类型': {
            '普通高考': 'GK',
            '高职分类考试': 'VE',
        },
        '招生省份': {'福建': 'FJ', '江苏': 'JS'},
        '招生批次': {'本科批': 'BK', '专科批': 'ZK', '专科提前批': 'ZT'},
    }

    def before_import_row(self, row, **kwargs):
        """
        在每行数据导入前进行预处理：
        根据 FIELD_MAPPINGS 映射字段值。
        """
        for field_name, mapping in self.FIELD_MAPPINGS.items():
            if field_name in row:
                row[field_name] = mapping.get(row[field_name], row[field_name])
        row['招生省份'] = normalize_province(row.get('招生省份')) or 'FJ'
        row['招生批次'] = _resolve_batch(row, row.get('考试类型'), row['招生省份'])
        return row