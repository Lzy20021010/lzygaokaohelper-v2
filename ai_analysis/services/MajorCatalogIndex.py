# -*- coding: utf-8 -*-
"""BE-W16-1：专科专业目录索引——闭集归位的唯一数据源。

🔴 只读 MajorCatalog（19 大类 / 97 小类 / 802 专业），结果进 Django cache 24h，不写库、不改表。
"""
from common.utils.CacheManager import CacheManager
from django.core.cache import cache

CACHE_TTL = 86400


def get_major_index():
    """返回 {names: {专业名:(大类,小类)}, subs: {小类:大类}, cats: set(大类),
             sub_majors: {(大类,小类):[专业名]}, cat_order: [大类], sub_order: {大类:[小类]}}"""
    key = CacheManager.get_key('core_data', 'major', 'catalog_index')
    idx = cache.get(key)
    if idx:
        return idx

    from core_data.models import MajorCatalog

    names, subs, cats, sub_majors = {}, {}, set(), {}
    for row in MajorCatalog.objects.values(
            'major_category', 'sub_category', 'major_name').iterator():
        cat, sub, name = row['major_category'], row['sub_category'], row['major_name']
        names[name] = (cat, sub)
        subs[sub] = cat
        cats.add(cat)
        sub_majors.setdefault((cat, sub), []).append(name)

    sub_order = {}
    for cat, sub in sub_majors:
        sub_order.setdefault(cat, []).append(sub)
    for cat in sub_order:
        sub_order[cat].sort()

    idx = {
        'names': names, 'subs': subs, 'cats': cats,
        'sub_majors': sub_majors,
        'cat_order': sorted(cats), 'sub_order': sub_order,
    }
    cache.set(key, idx, CACHE_TTL)   # 🔴 空结果也照写：目录缺失时归位全落 dropped，不静默编造
    return idx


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
