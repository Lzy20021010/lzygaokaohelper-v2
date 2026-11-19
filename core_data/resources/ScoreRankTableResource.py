from import_export import resources
from import_export.fields import Field

from common.province import normalize_province
from core_data.models import ScoreRankTable


class ScoreRankTableResource(resources.ModelResource):
    """一分一段表导入资源（BE-W21-42）。

    导入标识与模型唯一约束 ``unique_score_rank_row`` 的五列逐列一致；
    列名沿用既有资源的中文口径。
    """

    province = Field(attribute='province', column_name='省份')
    exam_type = Field(attribute='exam_type', column_name='考试类型')
    candidate_type = Field(attribute='candidate_type', column_name='考生类别')
    admission_year = Field(attribute='admission_year', column_name='年份')
    score = Field(attribute='score', column_name='分数')
    count = Field(attribute='count', column_name='本分数段人数')
    cumulative = Field(attribute='cumulative', column_name='累计人数')
    source = Field(attribute='source', column_name='数据来源')
    remark = Field(attribute='remark', column_name='备注')
    batch_line = Field(attribute='batch_line', column_name='批次线标记')

    class Meta:
        model = ScoreRankTable
        fields = (
            'province',
            'exam_type',
            'candidate_type',
            'admission_year',
            'score',
            'count',
            'cumulative',
            'source',
            'remark',
            'batch_line',
        )
        exclude = ['id']
        import_id_fields = ['province', 'exam_type', 'candidate_type', 'admission_year', 'score']

    def before_import_row(self, row, **kwargs):
        """省份只收两位缩略名（FJ／JS）：拒坏数据，不做隐式补省。"""
        raw = row.get('province')
        if raw is None or raw == '':
            raw = row.get('省份')
        if raw is not None and raw != '':
            code = normalize_province(raw)
            if code is None:
                raise ValueError('省份须为两位缩略名 FJ／JS')
            row['province'] = code
            if '省份' in row:
                row['省份'] = code

        # import_export 不调 full_clean，choices 不生效 ⇒ 标签映射 + 闭集校验
        batch_raw = row.get('batch_line')
        if batch_raw is None or batch_raw == '':
            batch_raw = row.get('批次线标记')
        if batch_raw:
            mapped = {'本科批控制线': 'BK', '专科批控制线': 'ZK'}.get(batch_raw, batch_raw)
            if mapped not in ('', 'BK', 'ZK'):
                raise ValueError('批次线标记须为 BK／ZK 或空')
            row['batch_line'] = mapped
            if '批次线标记' in row:
                row['批次线标记'] = mapped
