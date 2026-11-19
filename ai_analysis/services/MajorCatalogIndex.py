# -*- coding: utf-8 -*-
"""BE-W16-1：专科专业目录索引——闭集归位的唯一数据源。

🔴 只读 MajorCatalog（总量随目录导入变化），结果进 Django cache 2h，不写库、不改表。
"""
from common.utils.CacheManager import CacheManager
from django.core.cache import cache

CACHE_TTL = 7200


BATCH_LEVELS = {'BK': ('OG', 'VG'), 'ZK': ('JC',), 'ZT': ('JC',)}
DEFAULT_LEVELS = ('JC',)   # 未给批次时：当前业务只跑专科批


def levels_for_batch(batch):
    """批次 → 允许的目录层次。未知/空批次按 DEFAULT_LEVELS（当前仅专科批），不是猜测。"""
    return BATCH_LEVELS.get(str(batch or '').strip().upper(), DEFAULT_LEVELS)


def get_major_index():
    """代码为权威键、名字为多值索引的目录快照。

    返回 {by_code, by_name, ambiguous, subs, cats, sub_majors, cat_order, sub_order}。
    """
    key = CacheManager.get_key('core_data', 'major', 'catalog_index_v2')
    idx = cache.get(key)
    if idx:
        return idx

    from core_data.models import MajorCatalog

    by_code, by_name, subs, cats, sub_majors = {}, {}, {}, set(), {}
    for row in (MajorCatalog.objects.order_by('major_code')
                .values('major_code', 'education_level', 'major_category',
                        'sub_category', 'major_name').iterator()):
        code = row['major_code']
        cat, sub, name = row['major_category'], row['sub_category'], row['major_name']
        by_code[code] = {'level': row['education_level'], 'name': name, 'cat': cat, 'sub': sub}
        by_name.setdefault(name, []).append(code)
        subs[sub] = cat
        cats.add(cat)
        sub_majors.setdefault((cat, sub), []).append(name)

    ambiguous = sum(1 for codes in by_name.values() if len(codes) > 1)

    sub_order = {}
    for cat, sub in sub_majors:
        sub_order.setdefault(cat, []).append(sub)
    for cat in sub_order:
        sub_order[cat].sort()

    idx = {
        'by_code': by_code, 'by_name': by_name, 'ambiguous': ambiguous,
        'subs': subs, 'cats': cats,
        'sub_majors': sub_majors,
        'cat_order': sorted(cats), 'sub_order': sub_order,
    }
    cache.set(key, idx, CACHE_TTL)   # 🔴 空结果也照写：目录缺失时归位全落 dropped，不静默编造
    return idx


def resolve_major_name(name, levels=None):
    """返回 (cat, sub) 或 None。只在 levels 指定的目录集合内查；不唯一 ⇒ None（不猜）。"""
    idx = get_major_index()
    codes = idx['by_name'].get(name) or []
    if not codes:
        return None
    want = tuple(levels) if levels else DEFAULT_LEVELS
    by_code = idx['by_code']
    hit = [c for c in codes if by_code[c]['level'] in want]
    if len(hit) != 1:
        return None      # 0 条＝本批目录内没有该专业；≥2 条＝同集合内仍同名 ⇒ 不猜
    row = by_code[hit[0]]
    return (row['cat'], row['sub'])


def absorb_child_majors(items):
    """专业偏好父子归一：已选某大类时，其下的小类／专业不再单独列出。

    只按 lvl='CA' 与 cat 精确判定，幂等；不重排 pri、不动其它字段。
    供 QwenAnalyzer（AI 分析）与 DemandAnalysisDispatcher（规则引擎／缓存）共用。
    """
    rows = list(items or [])
    parents = set()
    for m in rows:
        if not isinstance(m, dict) or m.get('lvl') != 'CA':
            continue
        for key in ('name', 'cat'):
            val = str(m.get(key) or '').strip()
            if val:
                parents.add(val)
    if not parents:
        return rows
    return [
        m for m in rows
        if (not isinstance(m, dict)
            or m.get('lvl') not in ('SC', 'EX')
            or str(m.get('cat') or '').strip() not in parents)
    ]
