from import_export import resources
from import_export.fields import Field
from core_data.models import MajorCatalog

class MajorCatalogResource(resources.ModelResource):
    major_code = Field(attribute='major_code', column_name='专业代码')
    major_name = Field(attribute='major_name', column_name='专业名称')
    education_level = Field(attribute='education_level', column_name='学历层次')
    major_category = Field(attribute='major_category', column_name='专业大类名称')
    sub_category = Field(attribute='sub_category', column_name='专业小类名称')
    class Meta:
        model = MajorCatalog
        fields = (
            'major_code',
            'education_level',
            'major_name',
            'major_category',
            'sub_category'
        )
        import_order = fields
        import_id_fields = ['major_code', 'education_level']

    def before_import_row(self, row, **kwargs):
        level = (row.get('学历层次') or '').strip()
        if not level:
            raise ValueError('「学历层次」不能为空，请填 普通本科 / 职业本科 / 专科')
        row['学历层次'] = {'普通本科': 'OG', '本科': 'OG', '职业本科': 'VG', '专科': 'JC'}.get(level, level)
        if row['学历层次'] not in ('OG', 'VG', 'JC'):
            raise ValueError(f"学历层次取值非法：{level}，只接受 普通本科/职业本科/专科（OG/VG/JC）")