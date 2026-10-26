"""M4-3-OC-9d PM 独立验收探针（判据 1-11）。全包原子事务＋回滚，跑完库零变化。

不复用 IDE 探针 testscripts/probe_oc9d_k_override_20261026.py（避免自己出题自己判）。
"""
from django.db import transaction
from django.db.models import Count
from workflow.models import ExamYearParam
from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
from ai_analysis.services.GradientCalculator import GradientCalculator

P, F = [], []


def ok(no, cond, detail=''):
    (P if cond else F).append(no)
    print(('PASS' if cond else 'FAIL'), no, detail)


cnt0 = ExamYearParam.objects.count()
dist0 = dict(ExamYearParam.objects.values_list('status').annotate(n=Count('id')))

R = lambda st: st.get('diag') if st else None
Key = dict(exam_type='GK', candidate_type='LS', admission_year=2026, param_key='k_conversion')

with transaction.atomic():
    # ===== 判据 1：reviewed 零行 ⇒ 四值逐字不变 =====
    ScoreRankConverter.clear_cache()
    a = ScoreRankConverter.rank_to_score(25000, 'GK', 'LS', 2025, from_year=2026)
    b = ScoreRankConverter.rank_to_score(25000, 'GK', 'WL', 2025, from_year=2026)
    c = ScoreRankConverter.rank_to_score(25000, 'GK', 'LS', 2024, from_year=2026)
    d = ScoreRankConverter.rank_to_score(25000, 'GK', 'LS', 2026, from_year=2026)
    ok('1', (a, b, c, d) == (452, 569, 438, 469), f'A/B/C/D = {a}/{b}/{c}/{d}（基线 452/569/438/469）')

    st = {}
    ScoreRankConverter.clear_cache()
    ScoreRankConverter.rank_to_score(25000, 'GK', 'LS', 2025, from_year=2026, stats=st)
    dg = R(st) or {}
    ok('1b', dg.get('k_mode') == 'plan_only' and dg.get('k_used') == 0.0,
       f'k_mode={dg.get("k_mode")} k_used={dg.get("k_used")} k_plan={dg.get("k_plan")}')

    # ===== 判据 3：现成的 needs_mark 行 ⇒ None =====
    k3 = ScoreRankConverter.resolve_k('GK', 'LS', 2026)
    ok('3', k3 is None, f'needs_mark(0.101308→未审定) ⇒ resolve_k={k3!r}')

    # ===== 判据 7：无行（2027）⇒ None =====
    k7 = ScoreRankConverter.resolve_k('GK', 'LS', 2027)
    ok('7', k7 is None, f'2027 无行 ⇒ {k7!r}')

    row = ExamYearParam.objects.get(**Key)

    # ===== 判据 2：审定生效 =====
    row.status = 'reviewed'; row.reviewed_value = 0.2; row.save()
    k2 = ScoreRankConverter.resolve_k('GK', 'LS', 2026)
    ok('2', k2 == 0.2, f'resolve_k={k2!r} type={type(k2).__name__}')

    st = {}
    ScoreRankConverter.clear_cache()
    e2 = ScoreRankConverter.rank_to_score(25000, 'GK', 'LS', 2025, from_year=2026, stats=st, k_override=k2)
    dg = R(st) or {}
    ok('2b', dg.get('k_mode') == 'override' and dg.get('k_used') == 0.2,
       f'k_mode={dg.get("k_mode")} k_used={dg.get("k_used")} E={e2}')
    ok('2c', e2 != a, f'审定后 E={e2} vs 基线 A={a}（须不同，证明真的参与换算）')

    # ===== 判据 2d：真实推荐值 0.101308 ⇒ E 452→462 =====
    row.reviewed_value = 0.101308; row.save()
    k2d = ScoreRankConverter.resolve_k('GK', 'LS', 2026)
    ScoreRankConverter.clear_cache()
    st = {}
    e2d = ScoreRankConverter.rank_to_score(25000, 'GK', 'LS', 2025, from_year=2026,
                                           stats=st, k_override=k2d)
    ok('2d', e2d == 462, f'GK/LS 审定 0.101308 ⇒ E={e2d}（预期 462，基线 452，位次 25000→22700）'
                         f' k={k2d!r} k_mode={R(st).get("k_mode")}')

    # ===== 判据 2e：🔴 真实链路（_eq_for_year 内部自取，不经探针手动传）=====
    ScoreRankConverter.clear_cache()
    gc = object.__new__(GradientCalculator)          # 绕过 __init__，只为调实例方法
    e_real = gc._eq_for_year(25000, 'GK', 'LS', 2025, 452, 'eq', from_year=2026)
    ok('2e', e_real == 462, f'GradientCalculator._eq_for_year 端到端 ⇒ E={e_real}（预期 462，'
                            f'证明调用点真的把 resolve_k 结果传进去了）')
    ScoreRankConverter.clear_cache()
    e_real_plan = None
    row.status = 'needs_mark'; row.reviewed_value = None; row.save()
    e_real2 = gc._eq_for_year(25000, 'GK', 'LS', 2025, 452, 'eq', from_year=2026)
    ok('2f', e_real2 == 452, f'同一链路、回退 needs_mark ⇒ E={e_real2}（预期 452 = 降级路径未坏）')

    # ===== 判据 4：auto + suggested_value 有值 ⇒ None（不认建议值）=====
    row.status = 'auto'; row.reviewed_value = None; row.suggested_value = 0.5; row.save()
    k4 = ScoreRankConverter.resolve_k('GK', 'LS', 2026)
    ok('4', k4 is None, f'status=auto/suggested=0.5 ⇒ resolve_k={k4!r}')

    # ===== 判据 5：reviewed 但 reviewed_value=NULL ⇒ None =====
    row.status = 'reviewed'; row.reviewed_value = None; row.save()
    k5 = ScoreRankConverter.resolve_k('GK', 'LS', 2026)
    ok('5', k5 is None, f'reviewed+NULL ⇒ {k5!r}')

    # ===== 判据 6：脏数据 'abc' ⇒ None 且不抛错 =====
    row.reviewed_value = 'abc'; row.save()
    try:
        k6 = ScoreRankConverter.resolve_k('GK', 'LS', 2026)
        ok('6', k6 is None, f'reviewed="abc" ⇒ {k6!r}（未抛错）')
    except Exception as e:
        ok('6', False, f'抛错 {type(e).__name__}: {e}')

    # ===== 判据 11：库里有 reviewed，但调用方不传 ⇒ 仍 plan_only（证明不自动读库）=====
    row.status = 'reviewed'; row.reviewed_value = 0.2; row.save()
    ScoreRankConverter.clear_cache()
    st = {}
    e11 = ScoreRankConverter.rank_to_score(25000, 'GK', 'LS', 2025, from_year=2026, stats=st)
    dg = R(st) or {}
    ok('11', dg.get('k_mode') == 'plan_only' and e11 == 452,
       f'库有 reviewed=0.2 但未传 ⇒ E={e11}（须仍 452）k_mode={dg.get("k_mode")}')

    # ===== 判据 8：跨两年，k_override 不得救活 =====
    ScoreRankConverter.clear_cache()
    st = {}
    conv8 = ScoreRankConverter.convert_rank(25000, 'GK', 'LS', 2026, 2024, st, k_override=0.2)
    ok('8', conv8 is None and st.get('skipped_multi_year') == 1,
       f'2026→2024 带 k_override ⇒ conv={conv8!r} stats={st}')

    # ===== 判据 9：VE，k_override 不得救活 =====
    vrow = ExamYearParam.objects.get(exam_type='VE', candidate_type='GS',
                                     admission_year=2026, param_key='k_conversion')
    vrow.status = 'reviewed'; vrow.reviewed_value = 0.2; vrow.save()
    k9 = ScoreRankConverter.resolve_k('VE', 'GS', 2026)
    ScoreRankConverter.clear_cache()
    st = {}
    conv9 = ScoreRankConverter.convert_rank(25000, 'VE', 'GS', 2026, 2025, st, k_override=k9)
    ok('9', k9 == 0.2 and conv9 is None and st.get('skipped_non_gk') == 1,
       f'resolve_k={k9!r}（取到）但 conv={conv9!r} stats={st}')

    # ===== 判据 10：负系数保护 =====
    row.status = 'reviewed'; row.reviewed_value = -0.9; row.save()
    k10 = ScoreRankConverter.resolve_k('GK', 'LS', 2026)
    ScoreRankConverter.clear_cache()
    st = {}
    conv10 = ScoreRankConverter.convert_rank(25000, 'GK', 'LS', 2026, 2025, st, k_override=k10)
    ok('10', k10 == -0.9 and conv10 is None and st.get('k_out_of_range') == 1,
       f'k={k10} (1+k=0.1≤0.2) ⇒ conv={conv10!r} stats={st}')

    transaction.set_rollback(True)

# ===== 库零变化复核 =====
cnt1 = ExamYearParam.objects.count()
dist1 = dict(ExamYearParam.objects.values_list('status').annotate(n=Count('id')))
print('\n库行数', cnt0, '->', cnt1, '| status', dist0, '->', dist1)
ok('R', cnt0 == cnt1 == 60 and dist0 == dist1 and dist1.get('reviewed', 0) == 0,
   f'{cnt1} 行 / {dist1}')

print('\n================ 汇总 ================')
print('PASS =', len(P), '| FAIL =', len(F))
if F:
    print('FAIL 判据号 =', F)
