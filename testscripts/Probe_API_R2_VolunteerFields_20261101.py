"""API-R2 验收探针 · 志愿表要素字段 + 前一年参考数据 + 参考位次（19 条判据）

跑法（后端仓根，APIClient 进程内直调，不经 :8000）：
    /d/ProgramData/anaconda3/envs/gaokao_v2_env/python.exe manage.py shell -c "$(cat <本文件绝对路径>)"

🔴 前置：本探针要求 **API-R1-FIX2 已合入**（响应须含顶层 `data_year`）。
   若 P1 报「响应缺 data_year」，说明 FIX2 未合入，请先完成 API-R1-FIX2 再跑本探针。

背景：志愿表 15 列里有 3 列（招生代码 / 招生项目名称 / 专业代码）接口从未返回，
另有 5 列（前一年计划 / 最高分 / 最低分 / 平均分 / 投档位次）与 1 列（{Y}参考位次）
需要跨年数据。招生代码是录入省考试院系统的必填项，缺了这张表没有实际使用价值。

钉死基线（考生 6 / GK/WL / rank=119155 / data_year=2025）：
    convert_rank(119155, GK, WL, 2025→2024) = 107492  ⇒ factor = 1.108501
    候选组数 3,349；三个代码字段非空率 100%；prev_year 命中 2,213（66.1%）
    ref_rank = round(prev_year.admission_rank × 1.108501)

判据设计（红线 19 两步预检）：
- 分母可达性：P2/P3/P4 先断言 items 非空；P8 先断言 prev_year 键存在。
- 判据互斥：P11 精确钉死正向换算公式；反向换算（k 分母变 T(Y)）会差约 0.5% ⇒ 必 FAIL。
- 区分力：当前 HEAD（无这三个字段）P2/P3/P4/P6/P9 全部 FAIL。
"""
import time

from django.conf import settings
from rest_framework.test import APIClient

if 'testserver' not in settings.ALLOWED_HOSTS:
    settings.ALLOWED_HOSTS = list(settings.ALLOWED_HOSTS) + ['testserver']

URL = '/core_data/api/rank-recommend/'
TOK_IA = '4714e89ee1e03170b474b1cb60947fecb29c2765'       # fe_tester（IA）
TOK_CS_NONE = 'e1eded5929c5aa3333e6d2eed32621931dd7b6b2'   # fe_tester_cs（CS，名下 0 学生）

STU6 = 6
Y = 2025
PREV = 2024
STU_RANK = 119155
EXPECT_R_EQ = 107492
EXPECT_FACTOR = STU_RANK / float(EXPECT_R_EQ)      # 1.108501...
EXPECT_BC = {'rush': 217, 'stable': 523, 'safe': 1726, 'pillow': 873}

# FIX2 后 items 的键（API-R2 在其上新增 5 个）
FIX2_ITEM_KEYS = {
    'admission_major_id', 'admission_data_id', 'admission_year', 'university',
    'major', 'latest', 'history', 'rank_ratio', 'score_gap', 'suggest_band',
}
NEW_KEYS = {'project_code', 'project_name', 'major_code', 'prev_year', 'ref_rank'}

RESULTS = []


def check(cid, desc, cond, detail=''):
    RESULTS.append((cid, bool(cond), desc, detail))
    print(f"[{'PASS' if cond else 'FAIL'}] {cid} {desc}" + (f' | {detail}' if detail else ''))


def call(payload, tok=None, url=URL):
    c = APIClient()
    kw = {'format': 'json'}
    if tok:
        kw['HTTP_AUTHORIZATION'] = f'Token {tok}'
    r = c.post(url, data=payload, **kw)
    try:
        body = r.json()
    except Exception:
        body = None
    return r.status_code, body


def pos(v):
    s = str(v).strip() if v is not None else ''
    return int(s) if s.isdigit() and int(s) > 0 else None


# ---------- P1 前置：主链路 + FIX2 已合入 ----------
t0 = time.time()
st, b = call({'student_id': STU6, 'limit': 300}, TOK_IA)
elapsed = time.time() - t0
ok1 = st == 200 and isinstance(b, dict) and b.get('success') is True
check('P1', f'主链路 status=200 且 success=true（耗时 {elapsed:.2f}s）', ok1,
      f'status={st} success={b.get("success") if isinstance(b, dict) else "N/A"}')
if not ok1:
    print('SUMMARY 主链路不可用，后续判据无法进行')
    raise SystemExit(1)

items = b.get('items') or []
dy = b.get('data_year')
fix2_ok = dy == Y
check('P1b', f'响应含 data_year == {Y}（API-R1-FIX2 已合入，本探针前置）', fix2_ok,
      f'data_year={dy!r}' + ('' if fix2_ok else '  ⇒ FIX2 未合入，请先完成 API-R1-FIX2'))

# ---------- P2/P3/P4 三个代码字段存在且非空率 100% ----------
pre = len(items) > 0
for pid, key in (('P2', 'project_code'), ('P3', 'project_name'), ('P4', 'major_code')):
    if not pre:
        check(pid, f'items 含 {key} 且非空率 100%', False,
              '前提不成立：items 为空（本条不得真空通过）')
        continue
    miss = sum(1 for it in items if key not in it)
    null = sum(1 for it in items if not it.get(key))
    check(pid, f'items 含 {key} 且非空率 100%', miss == 0 and null == 0,
          f'缺键={miss} 空值={null} / 共 {len(items)} 条')

# ---------- P5 数据库回查：前 30 条的三个代码与库内一致 ----------
from core_data.models import AdmissionMajorCode as AMC  # noqa: E402
bad5 = []
for it in items[:30]:
    amc = AMC.objects.select_related('admission_code').filter(
        id=it.get('admission_major_id')).first()
    if amc is None:
        bad5.append((it.get('admission_major_id'), 'AM 不存在'))
        continue
    ac = amc.admission_code
    if (it.get('project_code'), it.get('project_name'), it.get('major_code')) != \
       (ac.project_code, ac.project_name, amc.major_code):
        bad5.append((it.get('admission_major_id'),
                     (it.get('project_code'), ac.project_code),
                     (it.get('major_code'), amc.major_code)))
check('P5', '前 30 条的三个代码字段与库内 AdmissionCode/AdmissionMajorCode 一致', not bad5,
      f'违规={bad5[:3]}')

# ---------- P6 prev_year 键存在（值可为 None） ----------
miss6 = sum(1 for it in items if 'prev_year' not in it)
check('P6', '每个 item 都含 prev_year 键（值可为 None）', pre and miss6 == 0,
      f'缺键={miss6} / 共 {len(items)} 条')

# ---------- P7 prev_year 非 None 时 admission_year == data_year - 1 ----------
bad7 = []
has_prev = 0
for it in items:
    pv = it.get('prev_year')
    if pv is None:
        continue
    has_prev += 1
    if pv.get('admission_year') != PREV:
        bad7.append((it.get('admission_major_id'), pv.get('admission_year')))
check('P7', f'prev_year 非 None 时 admission_year 恒为 {PREV}（禁止用当年数据冒充）',
      has_prev > 0 and not bad7,
      f'prev_year 非空={has_prev} 条，违规={bad7[:5]}'
      + ('' if has_prev > 0 else ' ← 前提不成立：无一命中，本条不得真空通过'))

# ---------- P8 prev_year 命中率落在 55%~75%（库内实测 66.1%） ----------
rate8 = (100.0 * has_prev / len(items)) if items else -1
check('P8', 'prev_year 命中率在 55%~75% 之间（全池实测 2,213/3,349 = 66.1%）',
      55.0 <= rate8 <= 75.0, f'命中 {has_prev}/{len(items)} = {rate8:.1f}%')

# ---------- P9 ref_rank 键存在 ----------
miss9 = sum(1 for it in items if 'ref_rank' not in it)
check('P9', '每个 item 都含 ref_rank 键（值可为 None）', pre and miss9 == 0,
      f'缺键={miss9} / 共 {len(items)} 条')

# ---------- P10 独立重算：ref_rank == round(prev_rank * 119155/107492) ----------
from ai_analysis.services.ScoreRankConverter import ScoreRankConverter as Conv  # noqa: E402
stats = {}
r_eq = Conv.convert_rank(STU_RANK, 'GK', 'WL', Y, PREV, stats=stats)
factor = STU_RANK / float(r_eq) if r_eq else None
check('P10', f'独立换算基准：convert_rank(119155,2025→2024) == {EXPECT_R_EQ}',
      r_eq == EXPECT_R_EQ, f'实得={r_eq} 期望={EXPECT_R_EQ} 系数={factor!r}')

bad11 = []
checked = 0
for it in items:
    pv = it.get('prev_year')
    pr = pos((pv or {}).get('admission_rank'))
    if pr is None:
        continue
    checked += 1
    want = int(round(pr * factor))
    if it.get('ref_rank') != want:
        bad11.append((it.get('admission_major_id'), pr, it.get('ref_rank'), want))
check('P11', f'ref_rank == round(prev_year.admission_rank × {EXPECT_FACTOR:.6f})（抽查全部可算行）',
      checked > 0 and not bad11,
      f'已核对={checked} 条 违规={bad11[:5]}')

# ---------- P12 prev_year 为 None ⇒ ref_rank 必为 None ----------
bad12 = [it.get('admission_major_id') for it in items
         if it.get('prev_year') is None and it.get('ref_rank') is not None]
no_prev = sum(1 for it in items if it.get('prev_year') is None)
check('P12', 'prev_year 为 None 时 ref_rank 必为 None（不编造、不用当年冒充）',
      has_prev > 0 and no_prev > 0 and not bad12,
      f'prev_year 非空={has_prev} 为空={no_prev} 违规={bad12[:5]}'
      + ('' if (has_prev > 0 and no_prev > 0) else ' ← 前提不成立：缺一类样本，本条不得真空通过'))

# ---------- P13 score 模式下 ref_rank 全为 None（VE 无一分一段表） ----------
st13, b13 = call({'student_id': STU6, 'limit': 100, 'mode': 'score'}, TOK_IA)
if st13 != 200:
    check('P13', 'mode=score 时 ref_rank 全为 None', False,
          f'status={st13} message={(b13 or {}).get("message")!r}')
else:
    i13 = b13.get('items') or []
    nz = sum(1 for it in i13 if it.get('ref_rank') is not None)
    hp13 = sum(1 for it in i13 if it.get('prev_year') is not None)
    check('P13', 'mode=score 时 ref_rank 全为 None（VE/分数模式不做位次换算）',
          len(i13) > 0 and hp13 > 0 and nz == 0,
          f'行数={len(i13)} prev_year非空={hp13} 非None的ref_rank={nz}'
          + ('' if hp13 > 0 else ' ← 前提不成立：无一命中 prev_year，本条不得真空通过'))

# ---------- P14 prev_year 的键集合固定 ----------
EXPECT_PV_KEYS = {'admission_year', 'planned_enrollment', 'highest_score',
                  'lowest_score', 'average_score', 'admission_rank', 'tuition_fee'}
bad14 = []
for it in items:
    pv = it.get('prev_year')
    if pv is None:
        continue
    if set(pv.keys()) != EXPECT_PV_KEYS:
        bad14.append(sorted(set(pv.keys()) ^ EXPECT_PV_KEYS))
        break
check('P14', f'prev_year 的键集合恒为 {sorted(EXPECT_PV_KEYS)}',
      has_prev > 0 and not bad14,
      f'prev_year 非空={has_prev} 差异={bad14[:2]}'
      + ('' if has_prev > 0 else ' ← 前提不成立：本条不得真空通过'))

# ---------- P15 回归：items 键集合 = FIX2 键 + 5 个新键（不多不少） ----------
EXPECT_ALL = FIX2_ITEM_KEYS | NEW_KEYS
bad15 = []
for it in items[:20]:
    if set(it.keys()) != EXPECT_ALL:
        bad15.append(sorted(set(it.keys()) ^ EXPECT_ALL))
        break
check('P15', '回归：items 键集合 = FIX2 键 + 5 个新键（无多无缺）', not bad15,
      f'差异={bad15[:2]}')

# ---------- P16 回归：band_counts 仍为 217/523/1726/873 ----------
bc = b.get('band_counts')
diff16 = {k: (EXPECT_BC[k], bc.get(k)) for k in EXPECT_BC
          if not isinstance(bc, dict) or bc.get(k) != EXPECT_BC[k]}
check('P16', '回归：band_counts 仍为 217/523/1726/873', not diff16,
      f'实际={[bc.get(k) if isinstance(bc, dict) else None for k in EXPECT_BC]} 偏差={diff16!r}')

# ---------- P17 回归：limit=100 四档配额仍 25/30/35/10 ----------
st17, b17 = call({'student_id': STU6, 'limit': 100}, TOK_IA)
ac17 = {}
for it in (b17.get('items') or []):
    ac17[it.get('suggest_band')] = ac17.get(it.get('suggest_band'), 0) + 1
base17 = {'rush': 25, 'stable': 30, 'safe': 35, 'pillow': 10}
diff17 = {k: (base17[k], ac17.get(k, 0)) for k in base17 if ac17.get(k, 0) != base17[k]}
check('P17', '回归：limit=100 四档配额仍为 25/30/35/10', st17 == 200 and not diff17,
      f'实际={[ac17.get(k, 0) for k in base17]} 偏差={diff17!r}')

# ---------- P18 回归：data_year 语义与鉴权未被破坏 ----------
st18, _b18 = call({'student_id': STU6, 'limit': 100, 'data_year': 2022}, TOK_IA)
st19, _b19 = call({'student_id': STU6, 'limit': 100}, None)
st20, _b20 = call({'student_id': STU6, 'limit': 100}, TOK_CS_NONE)
check('P18', '回归：data_year=2022⇒400、无 Token⇒403、CS 越权⇒403',
      st18 == 400 and st19 == 403 and st20 == 403,
      f'2022⇒{st18} 无Token⇒{st19} CS越权⇒{st20}')

# ---------- 汇总 ----------
passed = sum(1 for _c, ok, _d, _t in RESULTS if ok)
total = len(RESULTS)
print()
print('SUMMARY %d passed / %d failed / %d total' % (passed, total - passed, total))
print('RESULT %s' % ('ALL PASS' if passed == total else 'HAS FAILURE'))
if not fix2_ok:
    print('⚠️ data_year 缺失：API-R1-FIX2 尚未合入，本探针结果不具效力。')
