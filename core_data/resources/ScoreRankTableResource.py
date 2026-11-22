from import_export import resources
from import_export.fields import Field

from common.province import normalize_province
from core_data.models import ScoreRankTable


class ScoreRankTableResource(resources.ModelResource):
    """一分一段表导入资源（BE-W21-42）。

    导入标识与模型唯一约束 ``unique_score_rank_row`` 的五列逐列一致；
    列名沿用既有资源的中文口径。
    """

    province = Field(attribute='province', column_name='招生省份')
    admission_year = Field(attribute='admission_year', column_name='招生年份')
    exam_type = Field(attribute='exam_type', column_name='考试类型')
    candidate_type = Field(attribute='candidate_type', column_name='考生类别')
    score = Field(attribute='score', column_name='分数')
    count = Field(attribute='count', column_name='本分数段人数')
    cumulative = Field(attribute='cumulative', column_name='累计人数')
    batch_line = Field(attribute='batch_line', column_name='批次线标记')
    remark = Field(attribute='remark', column_name='备注')

    class Meta:
        model = ScoreRankTable
        fields = (
            'province',
            'admission_year',
            'exam_type',
            'candidate_type',
            'score',
            'count',
            'cumulative',
            'batch_line',
            'remark',
        )
        exclude = ['id']
        import_id_fields = ['province', 'exam_type', 'candidate_type', 'admission_year', 'score']

    def before_import_row(self, row, **kwargs):
        """省份只收两位缩略名（FJ／JS）：拒坏数据，不做隐式补省。"""
        raw = row.get('province')
        if raw is None or raw == '':
            raw = row.get('招生省份')
        if raw is None or raw == '':
            raw = row.get('省份')
        if raw is not None and raw != '':
            code = normalize_province({'福建': 'FJ', '江苏': 'JS'}.get(str(raw).strip(), raw))
            if code is None:
                raise ValueError('招生省份须为福建／江苏或两位缩略名 FJ／JS')
            row['province'] = code
            row['招生省份'] = code
            if '省份' in row:
                row['省份'] = code

        EXAM_TYPE_MAP = {'普通高考': 'GK', '高职分类考试': 'VE'}
        CANDIDATE_TYPE_MAP = {'物理组': 'WL', '历史组': 'LS'}

        exam_raw = row.get('考试类型')
        if exam_raw not in (None, ''):
            mapped = EXAM_TYPE_MAP.get(str(exam_raw).strip(), str(exam_raw).strip().upper())
            if mapped not in ('GK', 'VE'):
                raise ValueError('考试类型须为「普通高考」「高职分类考试」或 GK／VE')
            row['考试类型'] = mapped
            row['exam_type'] = mapped

        candidate_raw = row.get('考生类别')
        if candidate_raw not in (None, ''):
            mapped = CANDIDATE_TYPE_MAP.get(str(candidate_raw).strip(), str(candidate_raw).strip().upper())
            if mapped not in ('WL', 'LS'):
                raise ValueError('考生类别须为「物理组」「历史组」或 WL／LS')
            row['考生类别'] = mapped
            row['candidate_type'] = mapped

        year_raw = row.get('招生年份', row.get('年份'))
        if year_raw not in (None, ''):
            text = str(year_raw).strip()
            if not (text.isdigit() and len(text) == 4):
                raise ValueError('招生年份须为4位数字')
            row['招生年份'] = int(text)

        # import_export 不调 full_clean，choices 不生效 ⇒ 标签映射 + 闭集校验
        # 列不存在 ⇒ 不动（保住已有标记）；列存在但为空 ⇒ 按业务默认写 NB
        batch_raw = row.get('batch_line')
        if batch_raw is None:
            batch_raw = row.get('批次线标记')
        if batch_raw is not None:
            text = str(batch_raw).strip()
            mapped = {
                '': 'NB', 'NB': 'NB', '非批次线': 'NB',
                'BK': 'BK', '本科批控制线': 'BK',
                'ZK': 'ZK', '专科批控制线': 'ZK',
            }.get(text, text)
            if mapped not in ('NB', 'BK', 'ZK'):
                raise ValueError('批次线标记须为「非批次线」「本科批控制线」「专科批控制线」之一')
            row['batch_line'] = mapped
            row['批次线标记'] = mapped

        count_raw = row.get('count')
        if count_raw in (None, ''):
            count_raw = row.get('本分数段人数')
        if count_raw in (None, ''):
            raise ValueError('本分数段人数必填')

        return row
