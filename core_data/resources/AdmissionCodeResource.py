from import_export import resources, widgets
from import_export.fields import Field
from core_data.models import AdmissionCode, University

class AdmissionCodeResource(resources.ModelResource):
    # 自定义字段，用于接收导入数据中的中文列名
    admission_year = Field(attribute='admission_year', column_name='招生年份')
    exam_type = Field(attribute='exam_type', column_name='考试类型')
    university = Field(attribute='university', column_name='招生院校', widget=widgets.ForeignKeyWidget(University, 'name'))
    project_code = Field(attribute='project_code', column_name='招生项目代码')
    project_name = Field(attribute='project_name', column_name='招生项目名称')

    class Meta:
        model = AdmissionCode
        # 定义导入顺序
        fields = (
            'admission_year',
            'exam_type',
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
        }
    }

    def before_import_row(self, row, **kwargs):
        """
        在每行数据导入前进行预处理：
        根据 FIELD_MAPPINGS 映射字段值。
        """
        for field_name, mapping in self.FIELD_MAPPINGS.items():
            if field_name in row:
                row[field_name] = mapping.get(row[field_name], row[field_name])
        return row