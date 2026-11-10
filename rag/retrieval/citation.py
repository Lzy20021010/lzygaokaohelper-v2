"""引用溯源输出（M2-9）：把检索行转为带 source 的对外结构 + 无结果降级。

- 最小引用集 = rag.contracts.metadata.CITATION_FIELDS（6 键）——单一真相源，本层不另立。
- source 取数优先级：行标量（若调用方 output_fields 请求过）> DB 回查（按 admission_data_id 批量）
  > 仍缺则标 citation_incomplete=True（显式 null，绝不编造）。
- 无命中 → {'results': [], 'count': 0, 'degraded': True, 'message': <DEGRADED_MESSAGE>}（不编造）。
- 原行字段原样保留（只增不减）；结果顺序 = 传入顺序（排序由 M2-8 负责，本层不改序）。
- 只读：不写库/索引；非法参数 CitationError（不静默）。
- source 中 admission_data_id 仅在 DB 可回查时给出（锚点不可验真→显式 None，同 V7 口径）。
- numeric 口径 = rag.contracts.metadata.to_num（rank/planned 为 integer=True，与契约类型声明一致）。
"""
import logging

from django.conf import settings

from rag.contracts.metadata import CITATION_FIELDS, is_missing, to_num

logger = logging.getLogger(__name__)

RAW_FIELDS = ('planned_enrollment', 'highest_score', 'lowest_score',
              'average_score', 'admission_rank', 'tuition_fee')
NUMERIC_FIELDS = ('planned_enrollment_num', 'highest_score_num', 'lowest_score_num',
                  'average_score_num', 'admission_rank_num', 'tuition_fee_num')
_INT_NUMERIC = {'planned_enrollment_num', 'admission_rank_num'}   # to_num(integer=True)
EXAM_TYPE_DISPLAY = {'GK': '普通高考', 'VE': '高职分类招考'}
MISSING_PLACEHOLDER = '（缺失）'
# BE-W15-2：候选池展示所需的补充键（不在 25 键溯源契约内；只增不改，不参与 missing/citation 判定）
DISPLAY_EXTRA_FIELDS = ('admission_major_id', 'project_code', 'project_name', 'admission_major_code')


class CitationError(RuntimeError):
    pass


class CitationBuilder:
    def __init__(self):
        self.cfg = settings.RAG_CITATION_CONFIG

    # ---------- 锚点验真（只读） ----------

    @staticmethod
    def verify_anchor(admission_data_id):
        """真实 id -> True；不存在 -> False；非 int/bool/<=0 -> CitationError（报错从严）。"""
        if isinstance(admission_data_id, bool) or not isinstance(admission_data_id, int):
            raise CitationError('verify_anchor 入参必须为 int')
        if admission_data_id <= 0:
            raise CitationError('verify_anchor 入参必须为正整数')
        from core_data.models import AdmissionData
        return AdmissionData.objects.filter(id=admission_data_id).exists()

    # ---------- DB 批量回查（只读；口径对齐 M2-7：显式排除挂空） ----------

    def _db_lookup(self, ids):
        from core_data.models import AdmissionData
        out = {}
        ids = list(ids)
        if not ids:
            return out
        qs = (AdmissionData.objects
              .select_related('admission_major__admission_code__university', 'admission_major__major')
              .exclude(admission_major__major__isnull=True)
              .filter(id__in=ids))
        for d in qs:
            am = d.admission_major
            out[d.id] = {
                'source': {
                    'admission_data_id': d.id,
                    'university_name': am.admission_code.university.name,
                    'major_name': am.major.major_name,
                    'admission_year': am.admission_code.admission_year,
                    'exam_type': am.admission_code.exam_type,
                    'candidate_type_display': am.get_candidate_type_display(),
                    # BE-W15-2：候选池展示补充键
                    'admission_major_id': am.id,
                    'project_code': am.admission_code.project_code,
                    'project_name': am.admission_code.project_name,
                    'admission_major_code': am.major_code,
                },
                'raw': {f: getattr(d, f) for f in RAW_FIELDS},
            }
        return out

    # ---------- 主入口 ----------

    def build(self, rows, *, include_raw=None, include_numeric=None):
        """融合行 -> 带 source/citation 的溯源输出 dict（见模块 docstring 口径）。"""
        if not isinstance(rows, list):
            raise CitationError('rows 必须为 list（空 list 合法，走降级）')
        for r in rows:
            if not isinstance(r, dict):
                raise CitationError('rows 每项必须为 dict')
            aid = r.get('admission_data_id')
            if isinstance(aid, bool) or not isinstance(aid, int):
                raise CitationError('rows 每项必须含整数 admission_data_id')
        if include_raw is None:
            include_raw = bool(self.cfg['INCLUDE_RAW'])
        if include_numeric is None:
            include_numeric = bool(self.cfg['INCLUDE_NUMERIC'])
        if not isinstance(include_raw, bool) or not isinstance(include_numeric, bool):
            raise CitationError('include_raw/include_numeric 必须为 bool')

        if not rows:
            return {'results': [], 'count': 0, 'truncated': False, 'degraded': True,
                    'message': self.cfg['DEGRADED_MESSAGE']}

        max_n = int(self.cfg['MAX_RESULTS'])
        truncated = len(rows) > max_n
        if truncated:
            logger.warning('rows=%s 超 MAX_RESULTS=%s，已截断', len(rows), max_n)
            rows = rows[:max_n]

        # 锚点必须可验真 + 缺失回查 + raw/numeric 需要，故恒对全部行批量回查（只读、成本可忽略、确定性）
        db = self._db_lookup(sorted({r['admission_data_id'] for r in rows}))

        results = []
        for r in rows:
            aid = r['admission_data_id']
            entry = db.get(aid)
            row = dict(r)                                    # 原行键只增不减
            src, missing = {}, []
            for f in CITATION_FIELDS:
                if f == 'admission_data_id':
                    v = aid if entry is not None else None   # 锚点须 DB 可验真（V7 口径）
                else:
                    v = r.get(f)
                    if is_missing(v) and entry:
                        v = entry['source'].get(f)
                if is_missing(v):
                    src[f] = None
                    missing.append(f)
                else:
                    src[f] = v
            # BE-W15-2：把展示补充键并入 source（不影响 incomplete / citation 渲染）
            for f in DISPLAY_EXTRA_FIELDS:
                src[f] = None if entry is None else entry['source'].get(f)
            incomplete = bool(missing)
            ctx = dict(src)
            ctx['exam_type_display'] = EXAM_TYPE_DISPLAY.get(src['exam_type'], src['exam_type'])
            rendered = {}
            for k, v in ctx.items():
                rendered[k] = MISSING_PLACEHOLDER if (v is None or (isinstance(v, str) and v.strip() == '')) else str(v)
            try:
                citation = self.cfg['CITATION_TEMPLATE'].format(**rendered)
            except (KeyError, IndexError, ValueError) as e:
                raise CitationError(f'CITATION_TEMPLATE 渲染失败（配置错，不静默）: {e}') from e
            row['source'] = src
            row['citation'] = citation
            row['citation_incomplete'] = incomplete
            row['missing_fields'] = missing
            if incomplete:
                logger.warning('引用字段缺失（行标量+DB 回查后仍缺）: id=%s missing=%s', aid, missing)
            if include_raw:
                raw = entry['raw'] if entry else {}
                row['raw'] = {f: (None if is_missing(raw.get(f)) else raw.get(f)) for f in RAW_FIELDS}
            if include_numeric:
                raw = entry['raw'] if entry else {}
                row['numeric'] = {nf: to_num(raw.get(rf), integer=(nf in _INT_NUMERIC))
                                  for rf, nf in zip(RAW_FIELDS, NUMERIC_FIELDS)}
            results.append(row)

        return {'results': results, 'count': len(results), 'truncated': truncated,
                'degraded': False, 'message': ''}

    def close(self):
        """预留：无连接资源（与其余通道接口一致）。"""
        pass
