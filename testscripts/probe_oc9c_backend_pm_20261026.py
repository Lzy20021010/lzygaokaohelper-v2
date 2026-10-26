# PM 独立实测 · M4-3-OC-9c 后端半（不复用 IDE 探针）
# 跑法：python manage.py shell -c "$(cat this_file)"   ← 禁 shell < file
# 全包事务并回滚，跑完数据库零变化
from django.db import transaction
from django.conf import settings
from rest_framework.test import APIClient
from django.contrib.auth import get_user_model
from workflow.models import ExamYearParam
import json

# 🔴 shell 下 APIClient 的 host 是 testserver，Django 只在 test runner 里自动放行
settings.ALLOWED_HOSTS = list(settings.ALLOWED_HOSTS) + ['testserver']

U = get_user_model()
CS, IA, AS, ROOT = (U.objects.get(id=i) for i in (7, 6, 3, 1))
P, F = [], []


def chk(no, desc, got, want):
    ok = (got == want)
    (P if ok else F).append(no)
    print(('  PASS' if ok else '  FAIL'), '| 判据', no, '|', desc, '| got =', got, '| want =', want)


def cli(u):
    c = APIClient()
    c.force_authenticate(user=u)
    return c


LIST = '/workflow/api/exam-params/'


def url(pk, act=''):
    return f'{LIST}{pk}/{act}'


print('=== 账号 role 自检（判据 3/4/5 前提）===')
for tag, u in (('CS', CS), ('IA', IA), ('AS', AS), ('ROOT', ROOT)):
    print(' ', tag, 'id=', u.id, 'role=', getattr(u, 'role', None), 'super=', u.is_superuser)

with transaction.atomic():
    print('\n=== 判据 1 路由可达 ===')
    chk(1, 'IA GET list', cli(IA).get(LIST).status_code, 200)

    print('\n=== 判据 3 / 4 / 5 三账号权限 ===')
    r_cs_get = cli(CS).get(LIST)
    chk(3, 'CS GET list', r_cs_get.status_code, 200)
    chk(3, 'CS POST review', cli(CS).post(url(ExamYearParam.objects.first().id, 'review/'),
                                        {'value': 1, 'note': 'cs'}, format='json').status_code, 403)
    chk(4, 'AS GET list', cli(AS).get(LIST).status_code, 403)
    chk(4, 'AS POST review', cli(AS).post(url(ExamYearParam.objects.first().id, 'review/'),
                                        {'value': 1, 'note': 'as'}, format='json').status_code, 403)
    chk(5, 'IA GET list（同判据1，复测）', cli(IA).get(LIST).status_code, 200)

    print('\n=== 判据 6 拒绝批量（三种 body 形态）===')
    tgt = ExamYearParam.objects.filter(status='needs_mark').first().id
    r = cli(IA).post(url(tgt, 'review/'), {'decisions': [{'id': 1, 'value': 1}]}, format='json')
    chk(6, 'body={"decisions":[...]}', r.status_code, 400); print('    detail =', r.data.get('detail'))
    r = cli(IA).post(url(tgt, 'review/'), {'items': [{'id': 1, 'value': 1}]}, format='json')
    chk(6, 'body={"items":[...]}', r.status_code, 400); print('    detail =', r.data.get('detail'))
    r = cli(IA).post(url(tgt, 'review/'), [{'id': 1, 'value': 1}], format='json')
    chk(6, 'body=JSON 数组', r.status_code, 400); print('    detail =', r.data.get('detail'))

    print('\n=== 判据 7 + 8 + 9 needs_mark 必填理由 / 建议值不动 / 留痕 ===')
    row = ExamYearParam.objects.filter(status='needs_mark').exclude(id=tgt).first()
    before_sug = row.suggested_value
    before_sug_repr = json.dumps(before_sug, ensure_ascii=False, default=str)
    chk(7, 'needs_mark 无 note', cli(IA).post(url(row.id, 'review/'), {'value': 1}, format='json').status_code, 400)
    r = cli(IA).post(url(row.id, 'review/'), {'value': 1, 'note': 'PM 探针'}, format='json')
    chk(7, 'needs_mark 带 note', r.status_code, 200)
    row.refresh_from_db()
    chk(8, 'suggested_value 逐字不变', json.dumps(row.suggested_value, ensure_ascii=False, default=str), before_sug_repr)
    chk(8, 'reviewed_value == 传入值', row.reviewed_value, 1)
    chk(9, 'reviewed_by == 请求用户', row.reviewed_by_id, IA.id)
    chk(9, 'reviewed_at 非空', row.reviewed_at is not None, True)
    chk(9, 'note == 传入值', row.note, 'PM 探针')
    chk(9, 'status == reviewed', row.status, 'reviewed')

    print('\n=== 判据 10 空值须理由 ===')
    row2 = ExamYearParam.objects.filter(status='needs_mark').exclude(id__in=[tgt, row.id]).first()
    chk(10, 'value=null 无 note', cli(IA).post(url(row2.id, 'review/'), {'value': None}, format='json').status_code, 400)
    r = cli(IA).post(url(row2.id, 'review/'), {'value': None, 'note': 'PM 探针清空'}, format='json')
    chk(10, 'value=null 带 note', r.status_code, 200)
    row2.refresh_from_db()
    chk(10, 'reviewed_value is None', row2.reviewed_value is None, True)

    print('\n=== 判据 1（补）root 超管写入口 ===')
    row3 = ExamYearParam.objects.filter(status='needs_mark').exclude(id__in=[tgt, row.id, row2.id]).first()
    chk(1, 'ROOT GET list', cli(ROOT).get(LIST).status_code, 200)
    chk(1, 'ROOT POST review', cli(ROOT).post(url(row3.id, 'review/'), {'value': 2, 'note': 'root 探针'}, format='json').status_code, 200)

    print('\n=== 判据 11 列表含审定依据 ===')
    r11 = cli(IA).get(LIST, {'exam_type': 'VE', 'candidate_type': 'GS', 'admission_year': 2025})
    chk(11, 'VE/GS/2025 列表 200', r11.status_code, 200)
    rows11 = r11.data['results']
    t57 = [x for x in rows11 if x['id'] == 57]
    chk(11, 'id=57 存在', len(t57), 1)
    snap = t57[0]['calc_snapshot'] or {}
    print('    calc_snapshot keys =', list(snap.keys()))
    entry = snap.get('entry') or {}
    print('    entry keys =', list(entry.keys()))
    diag = snap.get('diag') or entry.get('diag') or {}
    print('    diag  keys =', list(diag.keys()))
    chk(11, 'diag 含四键', set(['k_plan', 'k_pop', 'k_suggest', 'k_mode']).issubset(set(diag.keys())), True)
    alt = entry.get('alt') or {}
    print('    entry.alt keys =', list(alt.keys()))
    chk(11, 'entry.alt 含三键', set(['gap_trimmed', 'gap_threshold', 'excluded_values']).issubset(set(alt.keys())), True)
    chk(11, 'id=56(avg_score) alt 仅 school_level（多口径才并列）',
        'school_level' in (([x for x in rows11 if x['id'] == 56][0]['calc_snapshot'] or {}).get('entry') or {}).get('alt', {}), True)

    print('\n=== 判据 12 combos 不受筛选影响 ===')
    r12 = cli(IA).get(LIST, {'admission_year': 2027})
    chk(12, 'admission_year=2027 results 为空', len(r12.data['results']), 0)
    chk(12, 'admission_year=2027 count=0', r12.data['count'], 0)
    chk(12, 'combos 仍全量(4 组)', len(r12.data['combos']), 4)
    print('    combos =', [(c['exam_type'], c['candidate_type'], c['admission_year'], c['total']) for c in r12.data['combos']])
    r12b = cli(IA).get(LIST, {'candidate_type': 'WL'})
    print('    反证：candidate_type=WL 命中', len(r12b.data['results']), '行（原词假设为 0，实际非空 ⇒ 原词有误）')

    print('\n=== 判据 13 响应体可控 ===')
    r13 = cli(IA).get(LIST, {'exam_type': 'GK', 'candidate_type': 'WL', 'admission_year': 2026})
    chk(13, 'GK/WL/2026 行数', len(r13.data['results']), 15)
    kb = len(r13.content) / 1024
    print(f'    content = {kb:.1f} KB')
    chk(13, '单组合 < 100 KB', kb < 100, True)

    transaction.set_rollback(True)

print('\n================ 汇总 ================')
print('PASS =', len(P), '| FAIL =', len(F))
if F:
    print('FAIL 判据号 =', sorted(set(F)))
from django.db.models import Count
print('DB 已回滚，行数复核 =', ExamYearParam.objects.count(),
      '| status 分布 =', dict(ExamYearParam.objects.values_list('status').annotate(n=Count('id'))))
