from import_export import resources, widgets
from import_export.fields import Field
from core_data.models import AdmissionCode, University
from common.province import normalize_province
from core_data.models.AdmissionCodeModel import BATCH_ORDER, normalize_batches, split_batches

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

def _resolve_batches(row, exam_type, province):
    """AC 批次解析：多值、必填。

    '本科批、专科批' → 'BK,ZK'；VE 缺省按专科批；GK 缺省直接拒绝（不做猜测）。
    江苏不接受专科提前批。
    """
    raw = (row.get('招生批次') or '').strip()
    if raw:
        codes = split_batches(raw)
        unknown = [code for code in codes if code not in BATCH_ORDER]
        if unknown:
            raise ValueError('招生批次取值非法：%s' % '、'.join(unknown))
        if province == 'JS' and 'ZT' in codes:
            raise ValueError('专科提前批仅在福建省设置，其他省份不接受该批次值')
        return ','.join(codes)
    if (exam_type or '').strip() == 'VE':
        return 'ZK'
    raise ValueError(
        '缺少招生批次：普通高考（GK）项目必须显式给出批次，可在同一条记录内多选')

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
            'province',
            'admission_year',
            'exam_type',
            'batch',
            'university',
            'project_code',
            'project_name'
        )
        import_order = fields
        exclude = ['id']
        import_id_fields = ['admission_year', 'exam_type', 'university', 'project_code', 'province']

    # 统一映射规则
    FIELD_MAPPINGS = {
        '考试类型': {
            '普通高考': 'GK',
            '高职分类考试': 'VE',
        },
        '招生省份': {'福建': 'FJ', '江苏': 'JS'},
        '招生批次': {'本科批': 'BK', '专科批': 'ZK', '专科提前批': 'ZT'},
    }

    def before_save_instance(self, instance, row, **kwargs):
        """同一项目多次导入不同批次时，把批次并入既有记录，不新增行。"""
        if not instance.pk:
            return
        old = (AdmissionCode.objects.filter(pk=instance.pk)
               .values_list('batch', flat=True).first())
        if old:
            instance.batch = normalize_batches(split_batches(old) + split_batches(instance.batch))

    def before_import_row(self, row, **kwargs):
        """
        在每行数据导入前进行预处理：
        根据 FIELD_MAPPINGS 映射字段值。
        """
        for field_name, mapping in self.FIELD_MAPPINGS.items():
            if field_name in row:
                row[field_name] = mapping.get(row[field_name], row[field_name])
        row['招生省份'] = normalize_province(row.get('招生省份')) or 'FJ'
        row['招生批次'] = _resolve_batches(row, row.get('考试类型'), row['招生省份'])
        if row['招生省份'] == 'JS' and str(row.get('考试类型') or '').strip() == 'VE':
            raise ValueError('江苏省不设置高职分类考试（VE），请改普通高考')
        missing = [label for label, value in (
            ('招生省份', row.get('招生省份')),
            ('招生年份', row.get('招生年份')),
            ('考试类型', row.get('考试类型')),
            ('招生院校', row.get('招生院校')),
            ('招生项目代码', row.get('招生项目代码')),
            ('招生项目名称', row.get('招生项目名称')),
        ) if not str(value or '').strip()]
        if missing:
            raise ValueError('导入数据缺少必填列值：' + '、'.join(missing))
        return row