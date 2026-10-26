# M4-3-OC-9d 探针：接审定 k（OC-8 换算链接入 ExamYearParam 审定值）
# 跑法：/d/ProgramData/anaconda3/envs/gaokao_v2_env/python.exe testscripts/probe_oc9d_k_override_20261026.py
# 覆盖判据 1-11；全包 transaction.atomic() + set_rollback(True)；跑完复核库零变化（仍 60 行 / {auto:15, needs_mark:45} / reviewed 0）
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'LzyGaokaoHelper.settings')
django.setup()

from django.db import transaction
from workflow.models import ExamYearParam
from ai_analysis.services.ScoreRankConverter import ScoreRankConverter

P, F = [], []


def chk(no, desc, got, want):
    ok = (got == want)
    (P if ok else F).append(no)
    print(('  PASS' if ok else '  FAIL'), '| 判据', no, '|', desc, '| got =', got, '| want =', want)


with transaction.atomic():
    print('=== 事务内基线（词 §1.4 现状，判据 1 前提）===')
    base_total = ExamYearParam.objects.count()
    base_dist = {s: ExamYearParam.objects.filter(status=s).count() for s in ('auto', 'needs_mark', 'reviewed')}
    print('  total =', base_total, '| dist =', base_dist)

    print('\n=== 判据 1 无审定值 ⇒ 数值零变化（GK/LS 2026→2025，rank=50000）===')
    st1a = {}
    v1a = ScoreRankConverter.rank_to_score(50000, 'GK', 'LS', 2025, from_year=2026, stats=st1a)
    st1b = {}
    v1b = ScoreRankConverter.rank_to_score(50000, 'GK', 'LS', 2025, from_year=2026, stats=st1b, k_override=None)
    d1 = st1a.get('diag', {})
    print('  rank_to_score =', v1a, '| k_mode =', d1.get('k_mode'), '| k_used =', d1.get('k_used'), '| k_plan =', d1.get('k_plan'))
    chk(1, '无审定值返回值=341 且与显式 k_override=None 逐字相同', (v1a == v1b and v1a == 341), True)
    chk(1, "k_mode=='plan_only' 且 k_used==k_plan", (d1.get('k_mode') == 'plan_only' and d1.get('k_used') == d1.get('k_plan')), True)

    row = ExamYearParam.objects.get(exam_type='GK', candidate_type='LS', admission_year=2026, param_key='k_conversion')

    print('\n=== 判据 3 只认 reviewed（现状 needs_mark）===')
    chk(3, 'needs_mark 行 resolve_k 返回 None', ScoreRankConverter.resolve_k('GK', 'LS', 2026), None)

    print('\n=== 判据 7 无行不报错（2027 该参数 0 行）===')
    chk(7, "admission_year=2027 resolve_k 返回 None", ScoreRankConverter.resolve_k('GK', 'LS', 2027), None)

    print('\n=== 判据 2 审定值生效 ===')
    row.status = ExamYearParam.STATUS_REVIEWED
    row.reviewed_value = 0.2
    row.save(update_fields=['status', 'reviewed_value'])
    rk = ScoreRankConverter.resolve_k('GK', 'LS', 2026)
    chk(2, 'reviewed=0.2 ⇒ resolve_k 返回 0.2 (float)', (rk, type(rk).__name__), (0.2, 'float'))
    st2 = {}
    v2 = ScoreRankConverter.rank_to_score(50000, 'GK', 'LS', 2025, from_year=2026, stats=st2, k_override=rk)
    d2 = st2.get('diag', {})
    print('  rank_to_score =', v2, '| k_mode =', d2.get('k_mode'), '| k_used =', d2.get('k_used'))
    chk(2, "k_mode=='override' 且 k_used==0.2", (d2.get('k_mode') == 'override' and d2.get('k_used') == 0.2), True)

    print('\n=== 判据 4 auto 也不认 ===')
    row.status = ExamYearParam.STATUS_AUTO
    row.suggested_value = 0.5
    row.save(update_fields=['status', 'suggested_value'])
    chk(4, "status='auto'+suggested=0.5 ⇒ resolve_k None", ScoreRankConverter.resolve_k('GK', 'LS', 2026), None)

    print('\n=== 判据 5 reviewed_value 为 NULL ===')
    row.status = ExamYearParam.STATUS_REVIEWED
    row.reviewed_value = None
    row.save(update_fields=['status', 'reviewed_value'])
    chk(5, "status='reviewed'+reviewed_value=None ⇒ None 不抛错", ScoreRankConverter.resolve_k('GK', 'LS', 2026), None)

    print('\n=== 判据 6 脏数据降级 ===')
    row.status = ExamYearParam.STATUS_REVIEWED
    row.reviewed_value = "abc"
    row.save(update_fields=['status', 'reviewed_value'])
    chk(6, "reviewed_value='abc' ⇒ None 不抛异常", ScoreRankConverter.resolve_k('GK', 'LS', 2026), None)

    print('\n=== 判据 8 跨两年不误用（2026→2024）===')
    row.status = ExamYearParam.STATUS_REVIEWED
    row.reviewed_value = 0.2
    row.save(update_fields=['status', 'reviewed_value'])
    st8 = {}
    cv8 = ScoreRankConverter.convert_rank(50000, 'GK', 'LS', 2026, 2024, stats=st8, k_override=0.2)
    chk(8, '跨两年 skipped_multi_year 返回 None 不被 k_override 救活', (cv8 is None and st8.get('skipped_multi_year') == 1), True)

    print('\n=== 判据 9 VE 不误用 ===')
    ve = ExamYearParam.objects.get(exam_type='VE', candidate_type='GS', admission_year=2026, param_key='k_conversion')
    ve.status = ExamYearParam.STATUS_REVIEWED
    ve.reviewed_value = 0.2
    ve.save(update_fields=['status', 'reviewed_value'])
    st9 = {}
    cv9 = ScoreRankConverter.convert_rank(50000, 'VE', 'GS', 2026, 2025, stats=st9, k_override=0.2)
    chk(9, 'VE skipped_non_gk 返回 None 不被 k_override 救活', (cv9 is None and st9.get('skipped_non_gk') == 1), True)

    print('\n=== 判据 10 负/近零系数保护（reviewed=-0.9 ⇒ 1+k=0.1）===')
    row.status = ExamYearParam.STATUS_REVIEWED
    row.reviewed_value = -0.9
    row.save(update_fields=['status', 'reviewed_value'])
    st10 = {}
    cv10 = ScoreRankConverter.convert_rank(50000, 'GK', 'LS', 2026, 2025, stats=st10, k_override=-0.9)
    chk(10, '1+k=0.1 ⇒ k_out_of_range 计数1 且返回 None', (cv10 is None and st10.get('k_out_of_range') == 1), True)

    print('\n=== 判据 11 不自动读库（库内有 reviewed，显式 k_override=None ⇒ 仍 plan_only）===')
    row.status = ExamYearParam.STATUS_REVIEWED
    row.reviewed_value = 0.2
    row.save(update_fields=['status', 'reviewed_value'])
    st11 = {}
    v11 = ScoreRankConverter.rank_to_score(50000, 'GK', 'LS', 2025, from_year=2026, stats=st11, k_override=None)
    d11 = st11.get('diag', {})
    print('  k_mode =', d11.get('k_mode'), '| k_used =', d11.get('k_used'))
    chk(11, "库内有 reviewed 但 k_override=None ⇒ k_mode=='plan_only'（证明无隐式读库）", d11.get('k_mode') == 'plan_only', True)

    transaction.set_rollback(True)
    print('\n=== 事务回滚完成 ===')

print('\n=== 库复核（回滚后必须零变化）===')
after_total = ExamYearParam.objects.count()
after_dist = {s: ExamYearParam.objects.filter(status=s).count() for s in ('auto', 'needs_mark', 'reviewed')}
print('  total =', after_total, '| dist =', after_dist)
chk('R', '库仍 60 行 / {auto:15, needs_mark:45} / reviewed 0', (after_total == 60 and after_dist == {'auto': 15, 'needs_mark': 45, 'reviewed': 0}), True)

print('\n=== 汇总 ===')
print('  PASS =', sorted(map(str, P)))
print('  FAIL =', sorted(F) if F else '无')
raise SystemExit(0 if not F else 1)
