"""
结构化（SQL/ORM）召回通道（M2-7）：白名单条件精确筛选 AdmissionData。

返回结构与 MilvusVectorStore.search() / BM25Retriever.search() 对齐：
  [{'admission_data_id': int, 'score': float, <output_fields...>}, ...]
🔴 score 固定 1.0：本通道为精确命中的【集合/硬约束】语义，无相关性分——
与稠密/稀疏通道分数【不可比较】；M2-8 应将本通道视为集合通道而非打分排序通道。
"""
import hashlib
import json
import logging

from django.conf import settings
from django.db.models import FloatField
from django.db.models.functions import Cast

from common.utils.CacheManager import CacheManager
from rag.vectorstore.milvus_client import _VARCHAR_FIELDS, _INT_FIELDS  # 标量口径与 M2-5/M2-6 同集

logger = logging.getLogger(__name__)


class StructuredError(RuntimeError):
    pass


# ---- criteria 白名单（§6.1）----
EQUAL_CRITERIA = {
    'admission_year': 'admission_major__admission_code__admission_year',
    'exam_type': 'admission_major__admission_code__exam_type',
    'candidate_type': 'admission_major__candidate_type',
    'target_region': 'admission_major__target_region',
    'admission_major_code': 'admission_major__major_code',
    'university_id': 'admission_major__admission_code__university_id',
    'major_id': 'admission_major__major_id',
    'project_code': 'admission_major__admission_code__project_code',
    'major_category': 'admission_major__major__major_category',
    'education_level': 'admission_major__admission_code__university__education_level',
    'school_nature': 'admission_major__admission_code__university__school_nature',
    'region': 'admission_major__admission_code__university__region',
}
CONTAINS_CRITERIA = {
    'university_name': 'admission_major__admission_code__university__name__icontains',
    'major_name': 'admission_major__major__major_name__icontains',
    'major_direction': 'admission_major__major_direction__icontains',
    'project_name': 'admission_major__admission_code__project_name__icontains',
}
# ---- 分数区间条件（T41）：值域语义，不能走等值/包含路径 ----
RANGE_CRITERIA = {
    # a 组：前一年实际录取分（库内绝对列，可直接下推 SQL）
    'lowest_score_min': ('lowest_score', 'gte'),
    'lowest_score_max': ('lowest_score', 'lte'),
    # b 组：当年参考分（不落库；先反推成 admission_rank 区间再下推，见 score_band）
    'ref_score_min': ('__ref_score__', 'gte'),
    'ref_score_max': ('__ref_score__', 'lte'),
}
LOWEST_RANGE_KEYS = frozenset({'lowest_score_min', 'lowest_score_max'})
REF_RANGE_KEYS = frozenset({'ref_score_min', 'ref_score_max'})
SCORE_MAX = 750.0

CRITERIA_KEYS = (frozenset(EQUAL_CRITERIA) | frozenset(CONTAINS_CRITERIA)
                 | frozenset(RANGE_CRITERIA))
ENUMS = {
    'exam_type': {'GK', 'VE'},
    'education_level': {'UG', 'JC'},
    'school_nature': {'PU', 'PR', 'SF', 'HM', 'OB'},
}
INT_KEYS = {'admission_year', 'university_id', 'major_id'}
SCALAR_KEYS = frozenset(_VARCHAR_FIELDS) | frozenset(_INT_FIELDS)   # 与 M2-5/M2-6 同集（10 键）


def _validate_criteria(criteria):
    """全部条件校验通过后才允许查询/缓存（非法不写缓存、不静默忽略）。"""
    if criteria is None:
        criteria = {}
    if not isinstance(criteria, dict):
        raise StructuredError('criteria 必须为 dict 或 None')
    unknown = set(criteria) - CRITERIA_KEYS
    if unknown:
        raise StructuredError(f'criteria 含未白名单键 {sorted(unknown)}')
    for key, value in criteria.items():
        if key in RANGE_CRITERIA:
            # 分数区间：数值型，拒绝 bool（bool 是 int 的子类，不拦会静默当 0/1）
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise StructuredError(f'{key} 必须为数值，收到 {value!r}')
            if not (0 < float(value) <= SCORE_MAX):
                raise StructuredError(f'{key} 需在 (0, {SCORE_MAX:g}] 内，收到 {value!r}')
            continue
        if key in INT_KEYS:
            if isinstance(value, bool) or not isinstance(value, int):
                raise StructuredError(f'{key} 必须为 int，收到 {value!r}')
            if key == 'admission_year' and not (1000 <= value <= 9999):
                raise StructuredError(f'admission_year 需为四位年份，收到 {value}')
            if key in ('university_id', 'major_id') and value <= 0:
                raise StructuredError(f'{key} 需为正整数，收到 {value}')
        else:
            if not isinstance(value, str) or value.strip() == '':
                raise StructuredError(f'{key} 必须为非空字符串，收到 {value!r}')
            if key in ENUMS and value not in ENUMS[key]:
                raise StructuredError(f'{key}={value!r} 不在枚举 {sorted(ENUMS[key])}')
    ref_keys = REF_RANGE_KEYS & set(criteria)
    if ref_keys:
        # 参考分是「参考年投档位次」的折算值，缺类别或年份就无法反推区间——报错从严，不静默忽略
        missing = {'candidate_type', 'admission_year'} - set(criteria)
        if missing:
            raise StructuredError(
                f'{sorted(ref_keys)} 需同时提供 {sorted(missing)}（参考分按类别与参考年折算）')
        if criteria.get('exam_type') not in (None, 'GK'):
            raise StructuredError('当年参考分仅对普通高考（GK）有效，'
                                  f"exam_type={criteria.get('exam_type')!r}")
    return criteria


class StructuredRetriever:
    """结构化召回通道（ORM 精确筛选 + CacheManager 结果缓存）。只读，不写任何业务表。"""

    def __init__(self):
        self.cfg = settings.RAG_SQL_CONFIG

    # ---------- 内部 ----------

    def _build_qs(self, criteria):
        from core_data.models import AdmissionData
        qs = AdmissionData.objects.select_related(
            'admission_major__admission_code__university', 'admission_major__major')
        # M2-2 挂空口径显式化：select_related 为 LEFT JOIN，不会自动排除 major 挂空行（213 条）；
        # 必须显式排除，否则本通道候选集与语料/Milvus/BM25（均已跳过挂空）不一致（见回执偏差②）
        qs = qs.exclude(admission_major__major__isnull=True)
        for key, value in criteria.items():
            if key in RANGE_CRITERIA:
                continue          # 值域条件单独走 _apply_score_ranges
            path = EQUAL_CRITERIA.get(key) or CONTAINS_CRITERIA.get(key)
            qs = qs.filter(**{path: value})
        qs = self._apply_score_ranges(qs, criteria)
        return qs.order_by('id')

    @staticmethod
    def _apply_score_ranges(qs, criteria):
        """两组分数区间落 SQL：a 组直接 Cast 比较；b 组先反推成 admission_rank 区间。"""
        lowest = {k: float(v) for k, v in criteria.items() if k in LOWEST_RANGE_KEYS}
        if lowest:
            # CharField 直 Cast 会被空串/非数字干扰，先显式排空
            qs = qs.exclude(lowest_score__isnull=True).exclude(lowest_score='')
            qs = qs.annotate(_score_num=Cast('lowest_score', FloatField()))
            if 'lowest_score_min' in lowest:
                qs = qs.filter(_score_num__gte=lowest['lowest_score_min'])
            if 'lowest_score_max' in lowest:
                qs = qs.filter(_score_num__lte=lowest['lowest_score_max'])

        ref = {k: float(v) for k, v in criteria.items() if k in REF_RANGE_KEYS}
        if ref:
            from .score_band import prev_rank_bounds
            data_year = int(criteria['admission_year']) + 1      # 参考年 +1 = 折算到的当年
            bounds = prev_rank_bounds(ref.get('ref_score_min'), ref.get('ref_score_max'),
                                      criteria.get('exam_type') or 'GK',
                                      criteria.get('candidate_type'), data_year)
            if bounds is None:
                return qs.none()      # 反演不成立（无分段表/区间落在表外）⇒ 空集，不退回全量
            lo, hi = bounds
            qs = qs.exclude(admission_rank__isnull=True).exclude(admission_rank='')
            qs = qs.annotate(_rank_num=Cast('admission_rank', FloatField()))
            # 两侧各外扩 1 个位次：保证不漏；多出来的由结果集精算收敛剔除
            qs = qs.filter(_rank_num__gte=lo - 1, _rank_num__lte=hi + 1)
        return qs

    @staticmethod
    def _row_scalars(d):
        am = d.admission_major
        row = {}
        for f in _VARCHAR_FIELDS:
            if f == 'candidate_type_display':
                v = am.get_candidate_type_display()
            elif f == 'admission_major_code':
                v = am.major_code          # 招生专业代码（≠ MajorCatalog.major_code）
            elif f == 'university_name':
                v = am.admission_code.university.name
            elif f == 'project_name':
                v = am.admission_code.project_name
            elif f == 'major_name':
                v = am.major.major_name if am.major else None
            elif f == 'exam_type':          # exam_type 挂在 admission_code 上（修复 getattr(am) 取空缺陷）
                v = am.admission_code.exam_type
            else:
                v = getattr(am, f, None)
            row[f] = str(v).strip() if v is not None and str(v).strip() != '' else ''
        row['admission_year'] = am.admission_code.admission_year
        return row

    def _cache_key(self, criteria, limit, output_fields):
        canon = json.dumps({'c': criteria, 'l': int(limit), 'o': sorted(output_fields) if output_fields else None},
                           sort_keys=True, ensure_ascii=False)
        h = hashlib.md5(canon.encode('utf-8')).hexdigest()
        return CacheManager.get_key('rag', 'structured_recall', h)

    # ---------- 对外 ----------

    def search(self, criteria=None, limit=None, output_fields=None, use_cache=True):
        """
        结构化精确召回（AND 语义）。
        - criteria=None/{} -> 受 limit 约束的全量前 N 条（非报错、非空）
        - limit 缺省 DEFAULT_LIMIT；> MAX_LIMIT 截断并 warning；<=0 返回 []
        - 输出行标量缺失统一落 ""（不落 None）；不返回 text；score=1.0 占位（不可跨通道比较）
        """
        crit = _validate_criteria(criteria)
        if limit is None:
            limit = int(self.cfg.get('DEFAULT_LIMIT', 50))
        limit = int(limit)
        if limit <= 0:
            return []
        max_limit = int(self.cfg.get('MAX_LIMIT', 1000))
        if limit > max_limit:
            logger.warning('limit=%s 超 MAX_LIMIT=%s，已截断', limit, max_limit)
            limit = max_limit
        if output_fields:
            unknown_out = set(output_fields) - SCALAR_KEYS
            if unknown_out:
                raise StructuredError(f'output_fields 含未知标量键 {sorted(unknown_out)}')

        ck = self._cache_key(crit, limit, output_fields)
        if use_cache:
            cached = CacheManager.get(ck)
            if cached is not None:
                return cached

        rows = []
        for d in self._build_qs(crit)[:limit]:
            item = {'admission_data_id': int(d.id), 'score': 1.0}
            if output_fields:
                scalars = self._row_scalars(d)
                for f in output_fields:
                    item[f] = scalars[f]
            rows.append(item)

        if use_cache:
            CacheManager.set(ck, rows, timeout=CacheManager.get_module_timeout(self.cfg.get('CACHE_TTL_KEY', 'rag')))
        return rows

    def count(self, criteria=None):
        """仅 COUNT（不取行、不走结果缓存；同样先校验）。"""
        crit = _validate_criteria(criteria)
        return self._build_qs(crit).count()

    def ids(self, criteria=None):
        """返回满足 criteria 的【全部】admission_data_id（升序、无 limit 截断）。
        供 M2-8 硬约束模式取白名单集合；先校验 criteria（同 search），非法抛 StructuredError。
        只读、不缓存。"""
        crit = _validate_criteria(criteria)
        return list(self._build_qs(crit).order_by('id').values_list('id', flat=True))

    def close(self):
        """预留：无连接资源（与其余通道接口一致）。"""
        pass
