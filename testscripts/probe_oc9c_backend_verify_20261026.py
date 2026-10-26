"""M4-3-OC-9c 后端半 运行时验收探针（2026-10-26）
判据 1,3,4,5,6,7,8,9,10,11,12,13 运行时实测（判据 2 已源码层过，14/15 另测）。
安全：全部包在 transaction.atomic + set_rollback(True)，跑完库零变化。
"""
from django.conf import settings
settings.ALLOWED_HOSTS = ['*']  # 探针内放开 DisallowedHost('testserver')

import json
from django.db import transaction
from django.test import Client
from django.contrib.auth import get_user_model
from workflow.models import ExamYearParam as P

User = get_user_model()
PASS = 0
FAIL = 0
LINES = []


def chk(name, cond, detail=''):
    global PASS, FAIL
    ok = bool(cond)
    if ok:
        PASS += 1
    else:
        FAIL += 1
    LINES.append('[%s] %s%s' % ('PASS' if ok else 'FAIL', name, ('  |  ' + str(detail)) if detail else ''))


def jpost(client, url, payload, ct='application/json'):
    return client.post(url, data=payload, content_type=ct)


def as_json(r):
    try:
        return r.json() if 'json' in (r.get('Content-Type') or '') else {}
    except Exception:
        return {}


with transaction.atomic():
    try:
        users = {u.username: u for u in User.objects.filter(id__in=[1, 3, 6, 7])}
        cs = users['fe_tester_cs']
        ia = users['fe_tester']
        asu = users['testas']
        root = users['root']
        chk('四账号实存', all(u is not None for u in (cs, ia, asu, root)),
            dict((k, getattr(v, 'role', None)) for k, v in users.items()))

        base = '/workflow/api/exam-params/'
        c = Client()
        c.force_login(ia)

        # ---- 判据 1：路由可达（IA）----
        r = c.get(base)
        chk('J1 GET list (IA) -> 200', r.status_code == 200, 'status=%s' % r.status_code)

        nm = P.objects.filter(status='needs_mark').order_by('id').first()
        chk('存在 needs_mark 行', nm is not None, 'id=%s' % (nm.id if nm else None))
        sv_before = nm.suggested_value
        url_rev = base + '%d/review/' % nm.id

        # ---- 判据 7：needs_mark 无 note -> 400；带 note -> 200 ----
        r7 = jpost(c, url_rev, {'value': 1})
        chk('J7 needs_mark 无 note -> 400', r7.status_code == 400,
            'status=%s body=%s' % (r7.status_code, as_json(r7).get('detail')))
        r7b = jpost(c, url_rev, {'value': 1, 'note': '判据7-审定'})
        chk('J7 needs_mark 带 note -> 200', r7b.status_code == 200, 'status=%s' % r7b.status_code)

        # ---- 判据 8/9：suggested_value 逐字不动 + 留痕 ----
        sv_after = P.objects.get(id=nm.id).suggested_value
        chk('J8 suggested_value 逐字相同', sv_before == sv_after,
            'before=%r after=%r' % (sv_before, sv_after))
        row8 = as_json(r7b)
        chk('J8 reviewed_value == 传入值', row8.get('reviewed_value') == 1,
            'rv=%r' % row8.get('reviewed_value'))
        db9 = P.objects.get(id=nm.id)
        chk('J9 status == reviewed', db9.status == 'reviewed', 'status=%s' % db9.status)
        chk('J9 reviewed_by == 请求用户(IA)', db9.reviewed_by_id == ia.id,
            'rid=%s user=%s' % (db9.reviewed_by_id, ia.id))
        chk('J9 reviewed_at 非空', db9.reviewed_at is not None)
        chk('J9 note == 传入值', db9.note == '判据7-审定', 'note=%r' % db9.note)

        # ---- 判据 10：value null 须理由 ----
        nm2 = P.objects.filter(status='needs_mark').exclude(id=nm.id).order_by('id').first()
        url_rev2 = base + '%d/review/' % nm2.id
        r10a = jpost(c, url_rev2, {'value': None})
        chk('J10 value=null 无 note -> 400', r10a.status_code == 400, 'status=%s' % r10a.status_code)
        r10b = jpost(c, url_rev2, {'value': None, 'note': '确认该参数不可用'})
        chk('J10 value=null 带 note -> 200', r10b.status_code == 200, 'status=%s' % r10b.status_code)
        chk('J10 reviewed_value is None', as_json(r10b).get('reviewed_value') is None,
            'rv=%r' % as_json(r10b).get('reviewed_value'))

        # ---- 判据 6：拒绝批量 ----
        nm3 = P.objects.filter(status='needs_mark').exclude(id__in=[nm.id, nm2.id]).order_by('id').first()
        url_rev3 = base + '%d/review/' % nm3.id
        r6a = jpost(c, url_rev3, {'decisions': [{'id': 1}]})
        chk('J6 decisions 数组 -> 400', r6a.status_code == 400, 'status=%s' % r6a.status_code)
        r6b = jpost(c, url_rev3, {'items': [{'id': 1}]})
        chk('J6 items 数组 -> 400', r6b.status_code == 400, 'status=%s' % r6b.status_code)
        r6c = jpost(c, url_rev3, [1, 2, 3])
        chk('J6 JSON 数组 body -> 400', r6c.status_code == 400, 'status=%s' % r6c.status_code)

        # ---- 判据 3：CS 可读不可写 ----
        ccs = Client()
        ccs.force_login(cs)
        r3g = ccs.get(base)
        chk('J3 CS GET -> 200', r3g.status_code == 200, 'status=%s' % r3g.status_code)
        r3p = jpost(ccs, url_rev3, {'value': 5, 'note': 'CS 尝试'})
        chk('J3 CS POST review -> 403', r3p.status_code == 403,
            'status=%s body=%s' % (r3p.status_code, as_json(r3p).get('detail')))

        # ---- 判据 4：AS 全拒 ----
        cas = Client()
        cas.force_login(asu)
        r4g = cas.get(base)
        chk('J4 AS GET -> 403', r4g.status_code == 403, 'status=%s' % r4g.status_code)
        r4p = jpost(cas, url_rev3, {'value': 5, 'note': 'AS 尝试'})
        chk('J4 AS POST review -> 403', r4p.status_code == 403, 'status=%s' % r4p.status_code)

        # ---- 判据 5：IA 读写均可（GET 已在 J1，POST 独立行）----
        nm4 = P.objects.filter(status='needs_mark').exclude(id__in=[nm.id, nm2.id, nm3.id]).order_by('id').first()
        r5 = jpost(c, base + '%d/review/' % nm4.id, {'value': 99, 'note': 'IA 审定'})
        chk('J5 IA POST review -> 200', r5.status_code == 200, 'status=%s' % r5.status_code)

        # ---- 判据 11：diag 四键 + VE entry.alt 三键 ----
        r11 = c.get(base + '?exam_type=VE&candidate_type=GS&admission_year=2025')
        chk('J11 VE/GS/2025 GET -> 200', r11.status_code == 200)
        rows11 = as_json(r11).get('results', [])
        ve_low = [x for x in rows11 if x.get('param_key') == 've_pub_low_score']
        if ve_low:
            snap = ve_low[0].get('calc_snapshot') or {}
            diag = snap.get('diag') or {}
            alt = ((snap.get('entry') or {}).get('alt')) or {}
            chk('J11 diag 四键', all(k in diag for k in ('k_plan', 'k_pop', 'k_suggest', 'k_mode')),
                'diag_keys=%s' % sorted(diag.keys()))
            chk('J11 entry.alt 三键', all(k in alt for k in ('gap_trimmed', 'gap_threshold', 'excluded_values')),
                'alt_keys=%s' % sorted(alt.keys()))
        else:
            chk('J11 VE ve_pub_low_score 行存在', False, 'rows=%d' % len(rows11))

        # ---- 判据 12：combos 不受筛选影响（本库 WL 有数据 GK/WL/2026×15，PM 预检假设不成立）----
        r12 = c.get(base + '?admission_year=2027')   # 2027 库中确无数据
        j12 = as_json(r12)
        chk('J12 2027 筛选 results 空', j12.get('results') == [], 'n=%d' % len(j12.get('results', [])))
        chk('J12 combos 仍全量(4)', len(j12.get('combos', [])) == 4, 'combos=%d' % len(j12.get('combos', [])))
        r12w = c.get(base + '?candidate_type=WL')
        chk('INFO WL 实况 results 非空(15)', len(as_json(r12w).get('results', [])) == 15, 'n=%d' % len(as_json(r12w).get('results', [])))

        # ---- 判据 13：单组合 15 行 < 100 KB ----
        r13 = c.get(base + '?exam_type=GK&candidate_type=LS&admission_year=2026')
        size = len(r13.content)
        chk('J13 单组合响应 < 100KB', r13.status_code == 200 and size < 100 * 1024,
            'bytes=%d' % size)
        rfull = c.get(base)
        chk('INFO 全量列表 bytes', True, 'bytes=%d' % len(rfull.content))

        # ---- root 超管兜底 ----
        cr = Client()
        cr.force_login(root)
        rr = cr.get(base)
        chk('J-root root GET -> 200', rr.status_code == 200, 'status=%s' % rr.status_code)

    except Exception as e:
        import traceback
        chk('EXCEPTION', False, repr(e))
        LINES.append(traceback.format_exc())

    transaction.set_rollback(True)

print('=' * 70)
print('PASS=%d  FAIL=%d' % (PASS, FAIL))
print('=' * 70)
for l in LINES:
    print(l)