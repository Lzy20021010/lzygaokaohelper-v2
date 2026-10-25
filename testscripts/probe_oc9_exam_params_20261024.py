# -*- coding: utf-8 -*-
"""M4-3-OC-9a 探针（只读）：一次跑完 GK WL/LS x 2023-2026 与 VE GS x 2023-2025，
   打印逐例摘要 + 文章逐项偏差对照表，并做判据 9/10/11 边界自证。
   红线：本文件全程只读（不含任何 ORM 写方法调用）。
   跑法：
     /d/ProgramData/anaconda3/envs/gaokao_v2_env/python.exe manage.py shell -c \
       "exec(open('testscripts/probe_oc9_exam_params_20261024.py', encoding='utf-8').read())"
"""
import json
import os
import sys

sys.path.insert(0, r'E:/Django/LzyGaokaoHelper-v2')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'LzyGaokaoHelper.settings')
import django  # noqa: E402

django.setup()

from ai_analysis.services.ExamParamCalculator import ExamParamCalculator as EPC  # noqa: E402
from core_data.models import ScoreRankTable  # noqa: E402


def _v(r, key):
    p = r['params'].get(key)
    if not p:
        return '?'
    if p['status'] == 'computed' and p['value'] is not None:
        return p['value']
    return p['status']


def one_line(r):
    p = r['params']
    et, ct, y, ry = r['meta']['exam_type'], r['meta']['candidate_type'], r['meta']['year'], r['meta']['ref_year']
    d = r['diag']
    missing = ','.join(r['missing']) if r['missing'] else '-'
    return (
        "%s %s %d(ref%d) | T=%s | benke=%s/%s | d_benke=%s | fj_pu=%s | jc=%s d=%s"
        " | k_used=%s(k_pop=%s) | v10=%s | v11=%s | v12=%s | missing=[%s]"
        % (et, ct, y, ry,
           _v(r, 'total_candidates'),
           _v(r, 'benke_line_score'), _v(r, 'benke_line_rank'),
           _v(r, 'benke_plan_delta'),
           _v(r, 'fj_pu_plan'),
           _v(r, 'jc_plan_total'), _v(r, 'jc_plan_delta'),
           d['k_used'], d['k_pop'],
           _v(r, 've_pub_avg_score'),
           _v(r, 've_pub_low_score'),
           _v(r, 've_priv_low_score'),
           missing)
    )


def bench_block(r):
    out = []
    for b in r['bench']:
        out.append("    bench[%s] ours=%s article=%s delta=%s delta_pct=%s"
                   % (b['key'], b['ours'], b['article'], b['delta'], b['delta_pct']))
    return out


def main():
    print('========== M4-3-OC-9a 考情参数纯算服务 · 探针（只读） ==========')
    print('spec_version =', EPC.SPEC_VERSION)

    runs = []
    for et, ct, years in (('GK', 'WL', [2023, 2024, 2025, 2026]),
                          ('GK', 'LS', [2023, 2024, 2025, 2026]),
                          ('VE', 'GS', [2023, 2024, 2025])):
        for y in years:
            r = EPC.derive(et, ct, y, y - 1)
            runs.append(r)

    print('\n---------- 逐例摘要（判据 14） ----------')
    for r in runs:
        print('  ' + one_line(r))

    print('\n---------- 文章逐项偏差对照（判据 12 / §8-8） ----------')
    for r in runs:
        if r['bench']:
            print('  %s %s %d:' % (r['meta']['exam_type'], r['meta']['candidate_type'], r['meta']['year']))
            for line in bench_block(r):
                print(line)

    print('\n---------- 边界：判据 9（GK WL 2019 无表年） ----------')
    r9 = EPC.derive('GK', 'WL', 2019)
    print('  #1 =', _v(r9, 'total_candidates'), '| #3 =', _v(r9, 'benke_line_rank'),
          '| missing =', r9['missing'])
    assert 'total_candidates' in r9['missing'], '判据9: missing 应含 total_candidates'
    assert _v(r9, 'total_candidates') == 'unavailable' and _v(r9, 'benke_line_rank') == 'unavailable'
    print('  [OK] 无异常、无插值（unavailable + missing 含 total_candidates）')

    print('\n---------- 边界：判据 10（VE NL 2025 非 GS） ----------')
    r10 = EPC.derive('VE', 'NL', 2025)
    for k in ('total_candidates', 'fj_pu_plan', 'jc_plan_total', 'k_conversion'):
        print('  #%-16s -> %s' % (k, _v(r10, k)))
    for k in ('ve_pub_avg_score', 've_pub_low_score', 've_priv_low_score'):
        print('  #%-16s -> %s' % (k, _v(r10, k)))
    assert _v(r10, 'total_candidates') == 'unavailable'
    assert _v(r10, 'fj_pu_plan') == 'unavailable'
    assert _v(r10, 'jc_plan_total') == 'unavailable'
    assert _v(r10, 'k_conversion') == 'unavailable'
    print('  [OK] 判据10 通过：#1/#5/#6/#8 unavailable，#10/#11/#12 依库内数据 computed/unavailable，无异常')

    print('\n---------- 边界：判据 11（幂等） ----------')
    a = EPC.derive('GK', 'WL', 2025, 2024)
    b = EPC.derive('GK', 'WL', 2025, 2024)
    aa = {k: v for k, v in a.items() if k != 'meta'}
    bb = {k: v for k, v in b.items() if k != 'meta'}
    sa = json.dumps(aa, sort_keys=True, ensure_ascii=False)
    sb = json.dumps(bb, sort_keys=True, ensure_ascii=False)
    print('  除 meta.generated_at 外逐字相同 =', sa == sb)
    assert sa == sb, '判据11: 两次 derive 应逐字一致（除 generated_at）'

    print('\n---------- 附加：§8-3 batch_line 标记行数 / §8-6 k diag ----------')
    n_benke = ScoreRankTable.objects.filter(batch_line='benke').count()
    print('  batch_line="benke" 标记行数 =', n_benke)
    print('  GK WL 2025->2024 diag =', json.dumps(a['diag'], ensure_ascii=False, sort_keys=True))
    print('\n========== 探针完成（全程只读） ==========')


if True:  # 探针经 exec() 载入，__name__ 非 __main__
    main()
