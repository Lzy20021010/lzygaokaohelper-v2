"""API-R1-FIX2 验收探针 · 候选池「只收当年在招」（P0-R3，22 条判据）

跑法（后端仓根，APIClient 进程内直调，不经 :8000）：
    /d/ProgramData/anaconda3/envs/gaokao_v2_env/python.exe manage.py shell -c "$(cat <本文件绝对路径>)"

背景（第 10 次判据缺陷）：API-R1-FIX 的 25 条探针只验「截断策略」（四档配额），
没验「进池资格」。现实现把 2023/2024/2025 三年的 AdmissionData 混进同一个候选池，
聚合键含 major_id，而同一专业跨年是不同的 AdmissionMajorCode 行 ⇒ 跨年合不并，
「取最新年」从未生效 ⇒ 池子里混进大量「当年已停招、考生根本报不了」的专业。
实测（考生 6，GK/WL，rank=119155）全池 4,834 组：
    latest.admission_year 分布 = 2025:3339 / 2024:714 / 2023:781
    ⇒ 非当年（停招）1,495 组 = 30.9%
附带问题：这些行的 rank_ratio 拿各自年份位次直接与 2025 考生位次相除，
违反「同一绝对位次跨年不可比」，且项目自己有 convert_rank 却没用。

本探针守的对象是「进池资格」，不是「映射自洽」也不是「截断策略」。

判据设计（红线 19 两步预检）：
- 分母可达性：R4/R5/R6/R7 均先断言 items 非空 且 band_counts 四键存在，
  前提不成立即判 FAIL（不真空通过）。
- 判据互斥：R6/R7 钉死「只收 2025」后的组级四档 217/523/1726/873（合计 3,339）；
  旧实现为 505/1174/2243/912（合计 4,834）⇒ 必 FAIL，且与「空池」「全池」互斥。
- 区分力：R4 要求 items 的 admission_year 恒等于 data_year；旧实现 30.9% 是
  2024/2023 ⇒ 必 FAIL。

⚠️ 本探针会临时把考生 id=6 的 admission_year 改为 2026 以验证降级分支（R15），
   finally 中无条件改回 2025。除此外不写库。
"""
import time

from django.conf import settings
from rest_framework.test import APIClient

if 'testserver' not in settings.ALLOWED_HOSTS:
    settings.ALLOWED_HOSTS = list(settings.ALLOWED_HOSTS) + ['testserver']

URL = '/core_data/api/rank-recommend/'
TOK_IA = '4714e89ee1e03170b474b1cb60947fecb29c2765'       # fe_tester（IA，可读全部）
TOK_CS_NONE = 'e1eded5929c5aa3333e6d2eed32621931dd7b6b2'   # fe_tester_cs（CS，名下 0 学生）

STU6 = 6
Y = 2025                       # 考生 6 的届次（库内有数据）
NO_DATA_YEAR = 2022            # 库内无数据的年份（用于显式指定 -> 400）
FALLBACK_YEAR = 2026           # 临时改考生届次为 2026（库内无）-> 应降级

# 钉死基线（考生 6 / GK/WL / rank=119155 / 只收 2025 / 组级五元组聚合）
EXPECT_BC = {'rush': 217, 'stable': 523, 'safe': 1726, 'pillow': 873}
EXPECT_SUM = 3339
OLD_SUM = 4834                 # 旧实现（三年混合）合计，用于证明池子确实缩小
EXPECT_YEARS = [2025, 2024, 2023]

BANDS = ('rush', 'stable', 'safe', 'pillow')
QUOTA = {'rush': 0.25, 'stable': 0.30, 'safe': 0.35, 'pillow': 0.10}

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


# ---------- R1 主链路 ----------
t0 = time.time()
st, b = call({'student_id': STU6, 'limit': 300}, TOK_IA)
elapsed = time.time() - t0
ok1 = st == 200 and isinstance(b, dict) and b.get('success') is True
check('R1', f'主链路 status=200 且 success=true（耗时 {elapsed:.2f}s）', ok1,
      f'status={st} success={b.get("success") if isinstance(b, dict) else "N/A"}')
if not ok1:
    print('SUMMARY 主链路不可用，后续判据无法进行')
    raise SystemExit(1)

items = b.get('items') or []
bc = b.get('band_counts')
dy = b.get('data_year')
fb = b.get('fallback')
dyu = b.get('data_years_used')

# ---------- R2 data_year 键存在且等于考生届次 ----------
check('R2', f'响应含顶层 data_year 且 == {Y}（考生 6 届次）', dy == Y,
      f'data_year={dy!r}（期望 {Y}）')

# ---------- R3 fallback 键存在且为 False（届次年份库内有数据） ----------
check('R3', '响应含顶层 fallback 且 == False（届次年份库内有数据，未降级）', fb is False,
      f'fallback={fb!r}')

# ---------- R4 进池资格（核心）：items 的 admission_year 恒等于 data_year ----------
pre4 = len(items) > 0
if not pre4:
    check('R4', 'items 的 admission_year 全部 == data_year（进池资格）', False,
          '前提不成立：items 为空（本条不得真空通过）')
else:
    yrs = {}
    for it in items:
        yrs[it.get('admission_year')] = yrs.get(it.get('admission_year'), 0) + 1
    bad4 = {k: v for k, v in yrs.items() if k != Y}
    check('R4', 'items 的 admission_year 全部 == data_year（进池资格）', not bad4,
          f'年份分布={dict(sorted(yrs.items(), key=lambda x: str(x[0]), reverse=True))} 违规={bad4!r}')

# ---------- R5 latest.admission_year 也恒等于 data_year ----------
pre5 = len(items) > 0
if not pre5:
    check('R5', 'items 的 latest.admission_year 全部 == data_year', False,
          '前提不成立：items 为空（本条不得真空通过）')
else:
    lyrs = {}
    for it in items:
        y = (it.get('latest') or {}).get('admission_year')
        lyrs[y] = lyrs.get(y, 0) + 1
    bad5 = {k: v for k, v in lyrs.items() if k != Y}
    check('R5', 'items 的 latest.admission_year 全部 == data_year', not bad5,
          f'latest 年份分布={dict(sorted(lyrs.items(), key=lambda x: str(x[0]), reverse=True))} 违规={bad5!r}')

# ---------- R6 band_counts 精确钉死（只收 2025 后的组级四档） ----------
pre6 = isinstance(bc, dict) and all(k in bc for k in BANDS)
if not pre6:
    check('R6', f'band_counts == {EXPECT_BC}（只收 {Y} 后的组级四档）', False,
          f'前提不成立：band_counts 缺键或类型错误 ⇒ {bc!r}（本条不得真空通过）')
else:
    diff6 = {k: (EXPECT_BC[k], bc.get(k)) for k in BANDS if bc.get(k) != EXPECT_BC[k]}
    check('R6', f'band_counts == {EXPECT_BC}（只收 {Y} 后的组级四档）', not diff6,
          f'实际={[bc.get(k) for k in BANDS]} 期望={[EXPECT_BC[k] for k in BANDS]} 偏差={diff6!r}')

# ---------- R7 池子规模：合计 == 3339 且显著小于旧实现的 4834 ----------
s7 = sum(bc.values()) if isinstance(bc, dict) else -1
check('R7', f'sum(band_counts) == {EXPECT_SUM} 且 < {OLD_SUM}（确实剔除了停招专业）',
      s7 == EXPECT_SUM and 0 < s7 < OLD_SUM,
      f'sum={s7} 期望={EXPECT_SUM} 旧实现={OLD_SUM}')

# ---------- R8 剔除规模：与旧实现之差应接近 1,495 组 ----------
check('R8', '被剔除的组数在 1,400~1,600 之间（旧 4,834 → 新 3,339 差 1,495）',
      isinstance(bc, dict) and 1400 <= (OLD_SUM - s7) <= 1600,
      f'剔除={OLD_SUM - s7} 组')

# ---------- R9 history 仍保留跨年数据（不得把 history 一起砍成当年一条） ----------
multi = sum(1 for it in items if len(it.get('history') or []) >= 2)
check('R9', 'items 中存在 history 长度 >= 2 的行（跨年 history 未被误删）', multi > 0,
      f'history>=2 的行数={multi} / 总行数={len(items)}')

# ---------- R10 组内 history 年份不重复 ----------
dup_year = 0
for it in items:
    ys = [h.get('admission_year') for h in (it.get('history') or [])]
    if len(ys) != len(set(ys)):
        dup_year += 1
check('R10', '任一 item 的 history 内不出现重复年份', dup_year == 0,
      f'重复年份的行数={dup_year}')

# ---------- R11 history 年份全部落在 data_years_used 内 ----------
pre11 = isinstance(dyu, list) and len(dyu) > 0
if not pre11:
    check('R11', 'history 的年份全部属于 data_years_used', False,
          f'前提不成立：data_years_used={dyu!r}（本条不得真空通过）')
else:
    out = set()
    for it in items:
        for h in (it.get('history') or []):
            if h.get('admission_year') not in dyu:
                out.add(h.get('admission_year'))
    check('R11', 'history 的年份全部属于 data_years_used', not out,
          f'data_years_used={dyu} 越界年份={sorted(out)!r}')

# ---------- R12 data_years_used 仍为库内最新三年（history 口径未变） ----------
check('R12', f'data_years_used == {EXPECT_YEARS}（history 仍取最新三年）', dyu == EXPECT_YEARS,
      f'data_years_used={dyu!r}')

# ---------- R13 数据库回查：items 的 admission_data_id 所在行年份 == data_year ----------
from core_data.models import AdmissionData  # noqa: E402
bad13 = []
for it in items[:50]:
    d = AdmissionData.objects.select_related('admission_major__admission_code').filter(
        id=it.get('admission_data_id')).first()
    if d is None or d.admission_major.admission_code.admission_year != Y:
        bad13.append((it.get('admission_data_id'),
                      d.admission_major.admission_code.admission_year if d else None))
check('R13', f'前 50 条的 admission_data_id 在库中确为 {Y} 年记录', not bad13,
      f'违规={bad13[:5]}')

# ---------- R14 显式指定 data_year=2024：items 年份全为 2024 ----------
st14, b14 = call({'student_id': STU6, 'limit': 100, 'data_year': 2024}, TOK_IA)
if st14 != 200:
    check('R14', '显式 data_year=2024 ⇒ items 的 admission_year 全为 2024', False,
          f'status={st14} body={(b14 or {}).get("message")!r}')
else:
    i14 = b14.get('items') or []
    yrs14 = {it.get('admission_year') for it in i14}
    check('R14', '显式 data_year=2024 ⇒ items 的 admission_year 全为 2024',
          len(i14) > 0 and yrs14 == {2024},
          f'data_year={b14.get("data_year")!r} 年份集合={yrs14!r} 行数={len(i14)}')

# ---------- R15 显式指定库内无数据的年份 ⇒ 400（不静默降级） ----------
st15, b15 = call({'student_id': STU6, 'limit': 100, 'data_year': NO_DATA_YEAR}, TOK_IA)
check('R15', f'显式 data_year={NO_DATA_YEAR}（库内无）⇒ 400 且 message 含年份', st15 == 400,
      f'status={st15} message={(b15 or {}).get("message")!r}')

# ---------- R16 届次年份库内无数据 ⇒ 降级到最新年 + fallback=true ----------
from workflow.models.StudentModel import Student  # noqa: E402
stu = Student.objects.filter(id=STU6).first()
orig_year = getattr(stu, 'admission_year', None)
fb_ok = fb_year = None
try:
    Student.objects.filter(id=STU6).update(admission_year=FALLBACK_YEAR)
    st16, b16 = call({'student_id': STU6, 'limit': 100}, TOK_IA)
    fb_ok = b16.get('fallback') if isinstance(b16, dict) else None
    fb_year = b16.get('data_year') if isinstance(b16, dict) else None
finally:
    Student.objects.filter(id=STU6).update(admission_year=orig_year)
check('R16', f'考生届次={FALLBACK_YEAR}（库内无）⇒ fallback=true 且 data_year 降级为 {Y}',
      st16 == 200 and fb_ok is True and fb_year == Y,
      f'status={st16} fallback={fb_ok!r} data_year={fb_year!r}（考生届次已还原为 {orig_year}）')

# ---------- R17 回归：limit=100 的四档配额仍为 25/30/35/10 ----------
st17, b17 = call({'student_id': STU6, 'limit': 100}, TOK_IA)
ac17 = {}
for it in (b17.get('items') or []):
    ac17[it.get('suggest_band')] = ac17.get(it.get('suggest_band'), 0) + 1
base17 = {k: int(100 * QUOTA[k]) for k in BANDS}          # 25 / 30 / 35 / 10
diff17 = {k: (base17[k], ac17.get(k, 0)) for k in BANDS if ac17.get(k, 0) != base17[k]}
check('R17', '回归：limit=100 四档配额仍为 25/30/35/10', st17 == 200 and not diff17,
      f'实际={[ac17.get(k, 0) for k in BANDS]} 期望={[base17[k] for k in BANDS]} 偏差={diff17!r}')

# ---------- R18 回归：limit=301 ⇒ 400 ----------
st18, _b18 = call({'student_id': STU6, 'limit': 301}, TOK_IA)
check('R18', '回归：limit=301 ⇒ 400', st18 == 400, f'status={st18}')

# ---------- R19 回归：student_id 不存在 ⇒ 404 ----------
st19, _b19 = call({'student_id': 999999, 'limit': 100}, TOK_IA)
check('R19', '回归：student_id 不存在 ⇒ 404', st19 == 404, f'status={st19}')

# ---------- R20 回归：CS 越权 ⇒ 403 ----------
st20, _b20 = call({'student_id': STU6, 'limit': 100}, TOK_CS_NONE)
check('R20', '回归：CS 访问非名下考生 ⇒ 403', st20 == 403, f'status={st20}')

# ---------- R21 回归：不带 Token ⇒ 403 ----------
st21, _b21 = call({'student_id': STU6, 'limit': 100}, None)
check('R21', '回归：不带 Token ⇒ 403（本项目无 401）', st21 == 403, f'status={st21}')

# ---------- R22 回归：items 的键集合未变更（只许增 data_year/fallback，不许动 items） ----------
EXPECT_ITEM_KEYS = {
    'admission_major_id', 'admission_data_id', 'admission_year', 'university',
    'major', 'latest', 'history', 'rank_ratio', 'score_gap', 'suggest_band',
}
EXPECT_LATEST_KEYS = {'admission_year', 'planned_enrollment', 'lowest_score',
                      'highest_score', 'average_score', 'admission_rank', 'tuition_fee'}
bad22 = []
for it in items[:20]:
    if set(it.keys()) != EXPECT_ITEM_KEYS:
        bad22.append(('item', sorted(set(it.keys()) ^ EXPECT_ITEM_KEYS)))
        break
    if set((it.get('latest') or {}).keys()) != EXPECT_LATEST_KEYS:
        bad22.append(('latest', sorted(set((it.get('latest') or {}).keys()) ^ EXPECT_LATEST_KEYS)))
        break
check('R22', '回归：items/latest 的键集合与 API-R1 完全一致（未增删）', not bad22,
      f'差异={bad22[:3]}')

# ---------- 汇总 ----------
passed = sum(1 for _c, ok, _d, _t in RESULTS if ok)
total = len(RESULTS)
print()
print('SUMMARY %d passed / %d failed / %d total' % (passed, total - passed, total))
print('RESULT %s' % ('ALL PASS' if passed == total else 'HAS FAILURE'))
