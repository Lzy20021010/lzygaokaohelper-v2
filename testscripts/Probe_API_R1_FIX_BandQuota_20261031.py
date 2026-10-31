"""API-R1-FIX 验收探针 · 位次/分数推荐的「档位配额」排序（22 条判据）
跑法（后端仓根，APIClient 进程内直调，不经 :8000）：
    /d/ProgramData/anaconda3/envs/gaokao_v2_env/python.exe manage.py shell -c "$(cat <本文件绝对路径>)"

背景（第 9 次判据缺陷）：API-R1 探针 R5/R6 只验「rank_ratio → suggest_band 映射自洽」，
而实现按 abs(log(ratio)) 全局升序 + items[:limit] 截断 ⇒ limit=300 返回 300 条全 stable，
四档实际分布 冲818/稳3,145/保4,188/垫1,073 被整体截掉，功能实质失效，但 17/17 仍全过。
本探针因此新增 R13/R13b/R14/R15/R16/R17 六条，专攻「四档覆盖度与配额」，守的对象是
「档位分布」而非「映射自洽」。

判据设计（红线 19 两步预检）：
- 分母可达性：R14/R15/R16 均先断言 band_counts 四档 > 0 且 sum >= limit，前提不成立即判 FAIL
  （不真空通过）；考生 6（GK/WL/rank=119155）四档为 818/3145/4188/1073，全部可达。
- 判据互斥：R16 的严格配额与 R14 的覆盖度不可能同时被「平均分配」或「只取接近度」两种错误实现满足。
- 区分力：R16 在 limit=100 时要求恰好 25/30/35/10；旧实现给 0/100/0/0 ⇒ 必 FAIL。
"""
import math
import time

from django.conf import settings
from rest_framework.test import APIClient

if 'testserver' not in settings.ALLOWED_HOSTS:
    settings.ALLOWED_HOSTS = list(settings.ALLOWED_HOSTS) + ['testserver']

URL = '/core_data/api/rank-recommend/'
TOK_IA = '4714e89ee1e03170b474b1cb60947fecb29c2765'       # fe_tester（IA，可读全部）
TOK_CS_NONE = 'e1eded5929c5aa3333e6d2eed32621931dd7b6b2'   # fe_tester_cs（CS，名下 0 学生）

RANK_WINDOW = [('rush', 0.60, 0.90), ('stable', 0.90, 1.10),
               ('safe', 1.10, 1.40), ('pillow', 1.40, None)]
SCORE_WINDOW = [('rush', -20, -5), ('stable', -5, 5),
                ('safe', 5, 20), ('pillow', 20, None)]

BANDS = ('rush', 'stable', 'safe', 'pillow')
QUOTA = {'rush': 0.25, 'stable': 0.30, 'safe': 0.35, 'pillow': 0.10}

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
    except Exception:                                          # noqa: BLE001
        body = None
    return r.status_code, body


def actual_counts(items):
    out = {b: 0 for b in BANDS}
    for it in items:
        b = it.get('suggest_band')
        if b in out:
            out[b] += 1
    return out


# ---------- R1 鉴权：无 token ----------
st, _ = call({'student_id': 6})
check('R1', '无 token 必须拒绝（403，本仓认证失败一律 403）', st == 403, f'status={st}')

# ---------- R2 主链路：GK 位次模式 limit=100 ----------
t0 = time.time()
st, b = call({'student_id': 6, 'limit': 100}, TOK_IA)
cost_100 = time.time() - t0
b = b or {}
items = b.get('items') or []
check('R2', 'student 6（GK/WL/rank=119155）返回 200', st == 200, f'status={st} cost={cost_100:.2f}s')
check('R2b', 'count > 0 且 items 非空', b.get('count', 0) > 0 and len(items) > 0, f"count={b.get('count')}")
check('R2c', '单次耗时 < 5s（仅在 200 时有意义）', st == 200 and cost_100 < 5.0,
      f'status={st} cost={cost_100:.2f}s')

# ---------- R3 顶层与 item 结构（band_counts 为 API-R1-FIX 新增键） ----------
top_keys = {'student_context', 'data_years_used', 'count', 'excluded', 'items', 'band_counts'}
check('R3', '顶层键齐全（含新增 band_counts）', top_keys <= set(b),
      f'missing={sorted(top_keys - set(b))}')

item_keys = {'admission_major_id', 'admission_data_id', 'admission_year', 'university',
             'major', 'latest', 'history', 'rank_ratio', 'score_gap', 'suggest_band'}
if items:
    miss = item_keys - set(items[0])
    check('R3b', 'item 键齐全（不得新增/删除 item 级键）', not miss, f'missing={sorted(miss)}')
else:
    check('R3b', 'item 键齐全（不得新增/删除 item 级键）', False, 'items 为空，无法校验')

# ---------- R4 模式判定 ----------
sc = b.get('student_context') or {}
check('R4', "GK 考生 mode='rank' 且 rank_source='student'",
      sc.get('mode') == 'rank' and sc.get('rank_source') == 'student', f'{sc}')

# ---------- R5 全量 band 自洽 ----------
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

# ---------- R6 下限不越界 ----------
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

# ---------- R7b 无重复 ----------
mids = [it.get('admission_major_id') for it in items]
dup = len(mids) - len(set(mids))
check('R7b', f'items 中 admission_major_id 无重复（共 {len(mids)} 条）', bool(items) and dup == 0,
      f'重复 {dup} 条' if items else 'items 为空，本条不可真空通过')

# ---------- R8 VE 考生走 score 模式 ----------
st2, b2 = call({'student_id': 1, 'limit': 100}, TOK_IA)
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

# ---------- R9/R10/R11/R12 契约不回退 ----------
st3, _ = call({'limit': 10}, TOK_IA)
check('R9', '无 student_id 且无 exam_type → 400', st3 == 400, f'status={st3}')
st4, _ = call({'student_id': 6}, TOK_CS_NONE)
check('R10', 'CS（名下 0 学生）读他人考生 → 403', st4 == 403, f'status={st4}')
st5, _ = call({'student_id': 6, 'limit': 301}, TOK_IA)
check('R11', 'limit=301 超硬上限 → 400', st5 == 400, f'status={st5}')
st6, b6 = call({'exam_type': 'GK', 'candidate_type': 'WL', 'rank': 119155, 'limit': 10}, TOK_IA)
b6 = b6 or {}
check('R12', '显式传参（无 student_id）可用，data_years_used == [2025,2024,2023]',
      st6 == 200 and b6.get('data_years_used') == [2025, 2024, 2023],
      f"status={st6} years={b6.get('data_years_used')}")

# ---------- R13 band_counts 结构 ----------
bc = b.get('band_counts')
bc_ok = isinstance(bc, dict) and set(bc) == set(BANDS) and all(
    isinstance(v, int) and not isinstance(v, bool) and v >= 0 for v in bc.values()) if isinstance(bc, dict) else False
check('R13', 'band_counts 为对象，键恰好 rush/stable/safe/pillow，值均为非负整数', bc_ok,
      f'band_counts={bc!r}')

# ---------- R13b band_counts 与 limit 无关（截断前计数，不是截断后计数） ----------
st7, b7 = call({'student_id': 6, 'limit': 300}, TOK_IA)
b7 = b7 or {}
bc300 = b7.get('band_counts')
items300 = b7.get('items') or []
same = bc_ok and isinstance(bc300, dict) and dict(bc) == dict(bc300)
check('R13b', 'band_counts 不随 limit 变化（limit=100 与 300 完全一致）', same,
      f'100={bc!r} 300={bc300!r}')
if isinstance(bc, dict) and bc:
    cov = all(bc.get(b, 0) >= actual_counts(items).get(b, 0) for b in BANDS)
else:
    cov = False
check('R13c', 'band_counts[档] >= items 中该档实际条数（计数为截断前口径）', cov,
      f'band_counts={bc!r} items={actual_counts(items)!r}')

# ---------- R14 四档覆盖度（核心：旧实现全 stable 必 FAIL） ----------
# 不依赖 band_counts：库内该考生四档为 冲818/稳3,145/保4,188/垫1,073，四档均有候选，
# 因此无论实现怎么排序，items 里四档都必须出现。旧实现（全局按接近度截断）给 0/100/0/0 ⇒ 必 FAIL。
ac = actual_counts(items)
missing = [x for x in BANDS if ac.get(x, 0) == 0]
check('R14', 'limit=100 的 items 中四档全部出现', bool(items) and not missing,
      f'实际分布={ac!r} 缺档={missing!r}' if items else 'items 为空，本条不可真空通过')

# ---------- R15 总量足够时必须取满 limit ----------
pre15 = isinstance(bc, dict) and sum(bc.values()) >= 100
got_len = len(items)
check('R15', 'sum(band_counts) >= limit ⇒ len(items) == limit（取满不缩水）',
      pre15 and got_len == 100,
      f'len(items)={got_len} sum(band_counts)={sum(bc.values()) if isinstance(bc, dict) else "契约缺失"} 前提={pre15}')

# ---------- R16 严格配额（四档均充足时，各档条数 == floor(limit*权重)） ----------
base = {x: int(100 * QUOTA[x]) for x in BANDS}          # 25 / 30 / 35 / 10，和为 100
if not isinstance(bc, dict) or set(bc) != set(BANDS):
    check('R16', 'limit=100 各档条数 == 25/30/35/10（严格配额）', False,
          f'契约缺失 band_counts ⇒ 无法判定是否充足，按缺陷计；实际分布={ac!r}')
else:
    sufficient = all(bc.get(x, 0) >= base[x] for x in BANDS)
    if not sufficient:
        check('R16', 'limit=100 各档条数 == 25/30/35/10（严格配额）', False,
              f'前提不成立：库内不足以填满配额 ⇒ base={base!r} band_counts={bc!r}')
    else:
        diff = {x: (base[x], ac.get(x, 0)) for x in BANDS if ac.get(x, 0) != base[x]}
        check('R16', 'limit=100 各档条数 == 25/30/35/10（严格配额）', not diff,
              f'期望(冲,稳,保,垫)=25/30/35/10 实际={[ac[x] for x in BANDS]} 偏差={diff!r}')

# ---------- R17 档内按接近度非降（分组不破坏组内排序） ----------
order_bad = []
for name in BANDS:
    seq = [abs(math.log(float(it['rank_ratio']))) for it in items
           if it.get('suggest_band') == name and it.get('rank_ratio') is not None]
    if any(seq[i] > seq[i + 1] + 1e-9 for i in range(len(seq) - 1)):
        order_bad.append((name, seq[:6]))
check('R17', '每档内部按 |ln(rank_ratio)| 非降（组内接近度序保持）',
      bool(items) and not order_bad, f'乱序档={order_bad!r}' if items else 'items 为空，本条不可真空通过')

# ---------- R18 limit=300 也须四档齐全（区分力对照：旧实现此档必 FAIL） ----------
bc300_ok = isinstance(bc300, dict) and all(bc300.get(x, 0) > 0 for x in BANDS)
ac300 = actual_counts(items300)
check('R18', 'limit=300 的 items 中四档全部出现且取满 300',
      bc300_ok and len(items300) == 300 and all(ac300.get(x, 0) > 0 for x in BANDS),
      f'len={len(items300)} 实际分布={ac300!r} 库内分布={bc300!r}')

ok = sum(1 for _, p, _, _ in RESULTS if p)
fail = len(RESULTS) - ok
print(f'\nSUMMARY  {ok} passed / {fail} failed / {len(RESULTS)} total')
print('RESULT', 'ALL PASS' if fail == 0 else f'{fail} FAILED')
