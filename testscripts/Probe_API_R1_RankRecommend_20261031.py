"""API-R1 验收探针 · 位次/分数推荐接口
跑法（后端仓根）：
    /d/ProgramData/anaconda3/envs/gaokao_v2_env/python.exe manage.py shell -c "$(cat <本文件绝对路径>)"

判据设计原则（红线 19 两步预检已过）：
- 分母可达性：所有用例引用库内真实存在的考生（id 1/6/7）与真实年份（2023-2025），无不可达断言。
- 判据互斥：R5/R8 做「全量 band 自洽」，若实现方把方向写反（把 gap<0 判成保、或把 rank_ratio<1 判成保），
  每一条 item 都会不一致而失败；若实现方写死 'stable' 也全量失败。不存在「有结果就算过」的弱判据。
- 越权用例用 fe_tester_cs（CS，名下 0 学生）读 student 6（归 testcs），必有 403。
"""
import time

from django.conf import settings
from rest_framework.test import APIClient

if 'testserver' not in settings.ALLOWED_HOSTS:
    settings.ALLOWED_HOSTS = list(settings.ALLOWED_HOSTS) + ['testserver']

URL = '/core_data/api/rank-recommend/'
TOK_IA = '4714e89ee1e03170b474b1cb60947fecb29c2765'      # fe_tester（IA，可读全部）
TOK_CS_NONE = 'e1eded5929c5aa3333e6d2eed32621931dd7b6b2'  # fe_tester_cs（CS，名下 0 学生）

RANK_WINDOW = [('rush', 0.60, 0.90), ('stable', 0.90, 1.10),
               ('safe', 1.10, 1.40), ('pillow', 1.40, None)]
SCORE_WINDOW = [('rush', -20, -5), ('stable', -5, 5),
                ('safe', 5, 20), ('pillow', 20, None)]

RESULTS = []


def check(cid, desc, cond, detail=''):
    RESULTS.append((cid, bool(cond), desc, detail))
    print(f"[{'PASS' if cond else 'FAIL'}] {cid} {desc}" + (f' | {detail}' if detail else ''))


def band_of(v, window):
    for name, lo, hi in window:
        if v >= lo and (hi is None or v < hi):
            return name
    return None


def call(payload, tok=None, url=URL):
    c = APIClient()
    kw = {'format': 'json'}
    if tok:
        kw['HTTP_AUTHORIZATION'] = f'Token {tok}'
    r = c.post(url, data=payload, **kw)
    try:
        body = r.json()
    except Exception:                                        # noqa: BLE001
        body = None
    return r.status_code, body


# ---------- R1 鉴权：无 token ----------
st, _ = call({'student_id': 6})
check('R1', '无 token 必须拒绝（403，本仓认证失败一律 403）', st == 403, f'status={st}')

# ---------- R2 主链路：GK 位次模式 ----------
t0 = time.time()
st, b = call({'student_id': 6, 'limit': 100}, TOK_IA)
cost = time.time() - t0
check('R2', 'student 6（GK/WL/rank=119155）返回 200', st == 200, f'status={st} cost={cost:.2f}s')
b = b or {}
check('R2b', 'count > 0 且 items 非空', b.get('count', 0) > 0 and len(b.get('items') or []) > 0,
      f"count={b.get('count')}")
check('R2c', '单次耗时 < 5s（仅在 200 时有意义）', st == 200 and cost < 5.0, f'status={st} cost={cost:.2f}s')

# ---------- R3 顶层与 item 结构 ----------
top_keys = {'student_context', 'data_years_used', 'count', 'excluded', 'items'}
check('R3', '顶层键齐全', top_keys <= set(b), f'missing={sorted(top_keys - set(b))}')
items = b.get('items') or []
item_keys = {'admission_major_id', 'admission_data_id', 'admission_year', 'university',
             'major', 'latest', 'history', 'rank_ratio', 'score_gap', 'suggest_band'}
if items:
    miss = item_keys - set(items[0])
    check('R3b', 'item 键齐全', not miss, f'missing={sorted(miss)}')
else:
    check('R3b', 'item 键齐全', False, 'items 为空，无法校验')

# ---------- R4 模式判定 ----------
sc = b.get('student_context') or {}
check('R4', "GK 考生 mode='rank' 且 rank_source='student'",
      sc.get('mode') == 'rank' and sc.get('rank_source') == 'student', f'{sc}')

# ---------- R5 全量 band 自洽（核心反例判据） ----------
bad = []
for it in items:
    r = it.get('rank_ratio')
    if r is None:
        bad.append((it.get('admission_major_id'), 'rank_ratio is None'))
        continue
    want = band_of(float(r), RANK_WINDOW)
    if want != it.get('suggest_band'):
        bad.append((it.get('admission_major_id'), f'ratio={r} want={want} got={it.get("suggest_band")}'))
check('R5', f'全部 {len(items)} 条 rank_ratio→suggest_band 映射自洽', bool(items) and not bad,
      f'不一致 {len(bad)} 条 例={bad[:3]}' if items else 'items 为空，本条不可真空通过')

# ---------- R6 下限不越界（ratio < 0.60 必须排除）----------
low = [it.get('admission_major_id') for it in items
       if it.get('rank_ratio') is not None and float(it['rank_ratio']) < 0.60]
check('R6', '无 rank_ratio < 0.60 的越界项', bool(items) and not low,
      f'越界 {len(low)} 条 例={low[:3]}' if items else 'items 为空，本条不可真空通过')

# ---------- R7 history 结构与排序 ----------
hist_bad = []
dy = set(b.get('data_years_used') or [])
for it in items:
    h = it.get('history') or []
    yrs = [x.get('admission_year') for x in h]
    if not h:
        hist_bad.append((it.get('admission_major_id'), 'history 为空'))
        continue
    if yrs != sorted(yrs):
        hist_bad.append((it.get('admission_major_id'), f'未升序 {yrs}'))
    if not set(yrs) <= dy:
        hist_bad.append((it.get('admission_major_id'), f'年份越界 {yrs} vs {sorted(dy)}'))
    if it.get('admission_year') not in yrs:
        hist_bad.append((it.get('admission_major_id'), f'history 缺自身年份 {it.get("admission_year")}'))
check('R7', 'history 升序 / 年份 ⊆ data_years_used / 含自身年份', bool(items) and not hist_bad,
      f'异常 {len(hist_bad)} 条 例={hist_bad[:3]}' if items else 'items 为空，本条不可真空通过')

# ---------- R7b item 不得重复（同一组合只能出一行，防「三年三条」重复） ----------
mids = [it.get('admission_major_id') for it in items]
dup = len(mids) - len(set(mids))
check('R7b', f'items 中 admission_major_id 无重复（共 {len(mids)} 条）', bool(items) and dup == 0,
      f'重复 {dup} 条' if items else 'items 为空，本条不可真空通过')

# ---------- R8 VE 考生走 score 模式 ----------
st2, b2 = call({'student_id': 1, 'limit': 100}, TOK_IA)   # VE/GS score=672 无 rank
b2 = b2 or {}
sc2 = b2.get('student_context') or {}
items2 = b2.get('items') or []
check('R8', "VE 考生（id=1）mode='score' 且返回 200/count>0",
      st2 == 200 and sc2.get('mode') == 'score' and b2.get('count', 0) > 0,
      f"status={st2} mode={sc2.get('mode')} count={b2.get('count')}")

bad2 = []
for it in items2:
    g = it.get('score_gap')
    if g is None:
        bad2.append((it.get('admission_major_id'), 'score_gap is None'))
        continue
    if it.get('rank_ratio') is not None:
        bad2.append((it.get('admission_major_id'), 'score 模式 rank_ratio 应为 null'))
    want = band_of(float(g), SCORE_WINDOW)
    if want != it.get('suggest_band'):
        bad2.append((it.get('admission_major_id'), f'gap={g} want={want} got={it.get("suggest_band")}'))
check('R8b', f'score 模式全部 {len(items2)} 条 score_gap→suggest_band 映射自洽',
      bool(items2) and not bad2,
      f'不一致 {len(bad2)} 条 例={bad2[:3]}' if items2 else 'items 为空，本条不可真空通过')

# ---------- R9 缺参 ----------
st3, _ = call({'limit': 10}, TOK_IA)
check('R9', '无 student_id 且无 exam_type → 400', st3 == 400, f'status={st3}')

# ---------- R10 越权 ----------
st4, _ = call({'student_id': 6}, TOK_CS_NONE)
check('R10', 'CS（名下 0 学生）读他人考生 → 403', st4 == 403, f'status={st4}')

# ---------- R11 limit 上限 ----------
st5, _ = call({'student_id': 6, 'limit': 301}, TOK_IA)
check('R11', 'limit=301 超硬上限 → 400', st5 == 400, f'status={st5}')

# ---------- R12 不依赖考生年份，data_years 动态取库内最新三年 ----------
st6, b6 = call({'exam_type': 'GK', 'candidate_type': 'WL', 'rank': 119155, 'limit': 10}, TOK_IA)
b6 = b6 or {}
check('R12', '显式传参（无 student_id）可用，data_years_used == [2025,2024,2023]',
      st6 == 200 and b6.get('data_years_used') == [2025, 2024, 2023],
      f"status={st6} years={b6.get('data_years_used')}")

ok = sum(1 for _, p, _, _ in RESULTS if p)
fail = len(RESULTS) - ok
print(f'\nSUMMARY  {ok} passed / {fail} failed / {len(RESULTS)} total')
print('RESULT', 'ALL PASS' if fail == 0 else f'{fail} FAILED')
