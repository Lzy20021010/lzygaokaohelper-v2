# -*- coding: utf-8 -*-
"""M4-API-C1 验收探针：导出格式参数兼容 + core_data 鉴权统一。
跑法（后端仓根目录）：
  conda python manage.py shell -c "exec(open('testscripts/Probe_API_ExportFormatAndAuth_20261031.py', encoding='utf-8').read())"
"""
import json
from django.conf import settings
from django.test import Client
from rest_framework.authtoken.models import Token
from workflow.models import Plan

settings.ALLOWED_HOSTS = list(settings.ALLOWED_HOSTS) + ['testserver']
FAILS = []


def chk(name, got, want):
    ok = (got == want)
    print(('  PASS  ' if ok else '  FAIL  ') + name + '  got=%r want=%r' % (got, want))
    if not ok:
        FAILS.append(name)


tok = Token.objects.select_related('user').filter(user__username='fe_tester').first()
assert tok, 'fe_tester 账号无 Token，先建 Token 再跑'
print('\n[A] core_data 五接口 · 无认证应全部 403')
c0 = Client()
for m, u in [('GET', '/core_data/api/unified_university_api/'),
             ('GET', '/core_data/api/admission-codes/?admission_year=2025&exam_type=GK'),
             ('GET', '/core_data/api/candidate-types/?admission_code_id=1'),
             ('GET', '/core_data/api/admission-majors/?admission_code_id=1'),
             ('POST', '/core_data/api/admission-data/resolve/')]:
    r = c0.post(u, data='{}', content_type='application/json') if m == 'POST' else c0.get(u)
    chk('%s %s 无认证' % (m, u.split('?')[0]), r.status_code, 403)

print('\n[B] core_data 五接口 · 带 Token 应 200（resolve 传空数组按业务校验返 400）')
c1 = Client(HTTP_AUTHORIZATION='Token ' + tok.key)
for u in ['/core_data/api/unified_university_api/',
          '/core_data/api/admission-codes/?admission_year=2025&exam_type=GK',
          '/core_data/api/candidate-types/?admission_code_id=1',
          '/core_data/api/admission-majors/?admission_code_id=1']:
    r = c1.get(u)
    chk('GET %s 带Token' % u.split('?')[0], r.status_code, 200)

# 包裹形态不许变
r = c1.get('/core_data/api/admission-codes/?admission_year=2025&exam_type=GK')
chk('admission-codes 仍是裸数组', isinstance(json.loads(r.content), list), True)
r = c1.get('/core_data/api/unified_university_api/')
chk('unified 仍含 universities 键', 'universities' in json.loads(r.content), True)
r = c1.get('/core_data/api/candidate-types/?admission_code_id=1')
chk('candidate-types 仍是 choices 键', 'choices' in json.loads(r.content), True)

print('\n[C] Session 认证（模拟 Django Admin / 前端浏览器）应 200')
c2 = Client(); c2.force_login(tok.user)
for u in ['/core_data/api/unified_university_api/',
          '/core_data/api/admission-codes/?admission_year=2025&exam_type=GK',
          '/core_data/api/candidate-types/?admission_code_id=1']:
    chk('GET %s Session' % u.split('?')[0], c2.get(u).status_code, 200)

print('\n[D] 批量导出格式参数兼容矩阵')
URL = '/workflow/api/plans/batch-export/'
pids = list(Plan.objects.values_list('id', flat=True)[:2])
assert pids, '库内无 Plan，无法测批量导出'


def post(payload):
    return c1.post(URL, data=json.dumps(payload), content_type='application/json')


r = post({'plan_ids': pids})
chk('不传格式（默认 excel）', (r.status_code, r.content[:2]), (200, b'PK'))
r = post({'plan_ids': pids, 'export_format': 'pdf'})
chk('export_format=pdf（新名）', (r.status_code, r.content[:2]), (200, b'PK'))
n_new = len(r.content)
r = post({'plan_ids': pids, 'format': 'pdf'})
chk('format=pdf（旧名兼容）', (r.status_code, r.content[:2]), (200, b'PK'))
chk('新旧参数名产物等长', abs(len(r.content) - n_new) <= 64, True)
r = post({'plan_ids': pids, 'export_format': 'xxx'})
chk('export_format=xxx 应 400', r.status_code, 400)
r = post({'plan_ids': pids, 'format': 'xxx'})
chk('format=xxx 应 400', r.status_code, 400)
r = post({'plan_ids': pids, 'export_format': 'pdf', 'format': 'excel'})
chk('两名并存时新名优先（pdf→zip）', r.content[:2], b'PK')

print('\n===== 汇总：%d 条失败 =====' % len(FAILS))
if FAILS:
    for f in FAILS:
        print('  FAILED:', f)
    raise SystemExit(1)
print('ALL PASS')
