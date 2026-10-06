from import_export import resources
from import_export.fields import Field
from core_data.models import MajorCatalog

class MajorCatalogResource(resources.ModelResource):
    major_code = Field(attribute='major_code', column_name='专业代码')
    major_name = Field(attribute='major_name', column_name='专业名称')
    major_category = Field(attribute='major_category', column_name='专业大类名称')
    sub_category = Field(attribute='sub_category', column_name='专业小类名称')
    class Meta:
        model = MajorCatalog
        fields = (
            'major_code',
            'major_name',
            'major_category',
            'sub_category'
        )
        import_order = fields
        import_id_fields = ['major_code']