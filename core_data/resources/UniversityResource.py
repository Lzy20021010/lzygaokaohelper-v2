from import_export import resources
from import_export.fields import Field
from ..models import University

class UniversityResource(resources.ModelResource):
    name = Field(attribute='name', column_name='学校名称')
    school_nature = Field(attribute='school_nature', column_name='办学性质')
    governing_body = Field(attribute='governing_body', column_name='主管部门')
    region = Field(attribute='region', column_name='所在地区')
    city = Field(attribute='city', column_name='所在城市')
    region_type = Field(attribute='region_type', column_name='地区类型')
    city_type = Field(attribute='city_type', column_name='城市类型')
    education_level = Field(attribute='education_level', column_name='办学层次')
    school_code = Field(attribute='school_code', column_name='学校标识码')

    class Meta:
        model = University
        fields = (
            'name',
            'school_nature',
            'governing_body',
            'region',
            'city',
            'region_type',
            'city_type',
            'education_level',
            'school_code'
        )
        import_order = fields
        import_id_fields = ['school_code']

    # 统一映射规则
    FIELD_MAPPINGS = {
        '办学性质': {
            '公办': 'PU',
            '民办': 'PR',
            '中外合作': 'SF',
            '港澳合作': 'HM',
            '境外分校': 'OB'
        },
        '地区类型': {
            '东部地区': 'EA',
            '中部地区': 'CE',
            '西部地区': 'WE',
            '福建沿海地区': 'FC',
            '福建内陆地区': 'FI'
        },
        '城市类型': {
            '一线城市': 'FT',
            '新一线城市': 'NF',
            '二线城市': 'ST',
            '三线城市': 'TT',
            '四线城市': 'FO',
            '五线城市': 'FI'
        },
        '办学层次': {
            '本科': 'UG',
            '专科': 'JC'
        }
    }

    def before_import_row(self, row, **kwargs):
        for field_name, mapping in self.FIELD_MAPPINGS.items():
            if field_name in row:
                row[field_name] = mapping.get(row[field_name], row[field_name])
        return row