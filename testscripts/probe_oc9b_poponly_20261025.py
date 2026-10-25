# -*- coding: utf-8 -*-
"""M4-3-OC-9b 探针（只读）：k 双缺退人数项 + 当年顶替（A 段纯算层）。

覆盖：
  - §5.1 k 三态八组（退化 2023/2026 四组 + 非退化 2024/2025 四组）
  - §5.2 GK WL/LS 2026 顶替四水平量 + VE GS 2026 三键（allow_ref_fallback=True）
  - 判据 4（退化审计键 k_mode=pop_only / k_plan=0.0）
  - 判据 6（增量 benke_plan_delta/jc_plan_delta 禁顶替）
  - 判据 7（默认关：fallback_used == []）
  - 判据 8（无副作用：2024/2025 开顶替后 params 逐字不变）
  - 判据 10（幂等）

红线：全程只读（不含任何 ORM 写方法调用）。
跑法：
  /d/ProgramData/anaconda3/envs/gaokao_v2_env/python.exe manage.py shell -c \
    "exec(open('testscripts/probe_oc9b_poponly_20261025.py', encoding='utf-8').read())"
"""
import json
import os
import sys

sys.path.insert(0, r'E:/Django/LzyGaokaoHelper-v2')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'LzyGaokaoHelper.settings')
import django  # noqa: E402

django.setup()

from ai_analysis.services.ExamParamCalculator import ExamParamCalculator as EPC  # noqa: E402


def kc(r):
    """k_conversion entry 摘要。"""
    p = r['params']['k_conversion']
    return (p.get('value'), p.get('status'), p.get('k_mode'), p.get('k_plan'))


def params_without_meta(r):
    return {k: v for k, v in r.items() if k != 'meta'}


def main():
    print('========== M4-3-OC-9b 探针（k 双缺退人数项 + 当年顶替，只读） ==========')
    print('spec_version =', EPC.SPEC_VERSION)

    # ---------- 判据 2/3：k 三态八组（§5.1） ----------
    expect = {
        ('GK', 'WL', 2023, 2022): (0.19031, 'needs_mark'),
        ('GK', 'LS', 2023, 2022): (-0.175638, 'needs_mark'),
        ('GK', 'WL', 2026, 2025): (0.016757, 'needs_mark'),
        ('GK', 'LS', 2026, 2025): (0.101308, 'needs_mark'),
        ('GK', 'WL', 2024, 2023): (0.09673, 'computed'),
        ('GK', 'WL', 2025, 2024): (0.108504, 'computed'),
        ('GK', 'LS', 2024, 2023): (0.01465, 'computed'),
        ('GK', 'LS', 2025, 2024): (-0.014856, 'computed'),
    }
    print('\n---------- §5.1 k 三态八组（判据 2/3） ----------')
    ok2 = ok3 = ok4 = 0
    for (et, ct, y, ry), (exp_v, exp_s) in expect.items():
        r = EPC.derive(et, ct, y, ry)
        v, s, kmode, kplan = kc(r)
        deg = y in (2023, 2026)
        good = (v == exp_v and s == exp_s)
        print('  %s %s %d->%d | k_conv=%s/%s | diag.k_used=%s k_mode=%s k_plan=%s | %s'
              % (et, ct, y, ry, v, s, r['diag']['k_used'], r['diag']['k_mode'],
                 r['diag']['k_plan'], 'OK' if good else 'FAIL(exp %s/%s)' % (exp_v, exp_s)))
        if deg:
            ok2 += good
            # 判据 4：退化组审计键
            if kmode == 'pop_only' and kplan == 0.0 and r['diag']['k_mode'] == 'pop_only':
                ok4 += 1
            else:
                print('    [判据4 FAIL] k_mode=%s k_plan=%s diag.k_mode=%s' % (kmode, kplan, r['diag']['k_mode']))
        else:
            ok3 += good
    assert ok2 == 4, '判据2: 退化四组应全过 (%d/4)' % ok2
    assert ok3 == 4, '判据3: 非退化四组应全过 (%d/4)' % ok3
    assert ok4 == 4, '判据4: 退化审计键应全过 (%d/4)' % ok4
    print('  [OK] 判据2 退化四组 4/4；判据3 非退化四组 4/4；判据4 审计键 4/4')

    # ---------- 判据 5/6：GK 2026 顶替（§5.2） ----------
    print('\n---------- §5.2 GK WL/LS 2026 顶替（判据 5/6） ----------')
    gk_exp = {
        'WL': {'benke_line_score': 441, 'benke_line_rank': 119155,
               'jc_plan_total': 59360, 'fj_pu_plan': 27917},
        'LS': {'benke_line_score': 450, 'benke_line_rank': 25562,
               'jc_plan_total': 16226, 'fj_pu_plan': 8009},
    }
    for ct in ('WL', 'LS'):
        r = EPC.derive('GK', ct, 2026, 2025, allow_ref_fallback=True)
        for k, exp in gk_exp[ct].items():
            e = r['params'][k]
            good = (e['value'] == exp and e['status'] == 'needs_mark'
                    and e.get('source_year') == 2025 and e.get('fallback') is True)
            print('  %s %-18s value=%s status=%s sy=%s fb=%s | %s'
                  % (ct, k, e['value'], e['status'], e.get('source_year'),
                     e.get('fallback'), 'OK' if good else 'FAIL(exp %s)' % exp))
            assert good, '判据5 FAIL: %s %s' % (ct, k)
        # 判据 6：增量禁顶替
        for k, exp_s in (('benke_plan_delta', 'needs_mark'), ('jc_plan_delta', 'unavailable')):
            e = r['params'][k]
            assert e['value'] is None and e['status'] == exp_s, '判据6 FAIL: %s %s=%s' % (ct, k, e)
            print('  %s %-18s value=None status=%s (禁顶替 OK)' % (ct, k, e['status']))
        fb = r['diag']['fallback_used']
        assert fb == ['benke_line_score', 'benke_line_rank', 'jc_plan_total', 'fj_pu_plan'], fb
        print('  %s fallback_used = %s (顺序 OK)' % (ct, fb))
    print('  [OK] 判据5 GK 顶替四水平量 2/2 组；判据6 增量禁顶替 2/2 组')

    # ---------- 判据 5（VE 补充例） ----------
    print('\n---------- §5.2 VE GS 2026 顶替（判据 5 VE 盲区） ----------')
    rv = EPC.derive('VE', 'GS', 2026, 2025, allow_ref_fallback=True)
    for k, exp in (('ve_pub_avg_score', 639.9), ('ve_pub_low_score', 584),
                   ('ve_priv_low_score', 220)):
        e = rv['params'][k]
        good = (e['value'] == exp and e['status'] == 'needs_mark'
                and e.get('source_year') == 2025 and e.get('fallback') is True)
        print('  %-18s value=%s status=%s sy=%s fb=%s | %s'
              % (k, e['value'], e['status'], e.get('source_year'),
                 e.get('fallback'), 'OK' if good else 'FAIL(exp %s)' % exp))
        assert good, '判据5 VE FAIL: %s' % k
    fb_v = rv['diag']['fallback_used']
    assert fb_v == ['ve_pub_avg_score', 've_pub_low_score', 've_priv_low_score'], fb_v
    print('  fallback_used = %s (三元素 OK)' % fb_v)
    kv = rv['params']['k_conversion']
    assert kv['value'] is None and kv['status'] == 'unavailable', kv
    print('  k_conversion = %s/%s (与改前逐字相同 OK)' % (kv['value'], kv['status']))
    print('  [OK] 判据5 VE 三键 1/1 组')

    # ---------- 判据 7：默认关 ----------
    print('\n---------- 判据 7：默认关 ----------')
    r7 = EPC.derive('GK', 'WL', 2026, 2025)
    for k, exp_s in (('benke_line_score', 'needs_mark'), ('benke_line_rank', 'needs_mark'),
                     ('jc_plan_total', 'unavailable'), ('fj_pu_plan', 'unavailable')):
        e = r7['params'][k]
        assert e['value'] is None and e['status'] == exp_s, '判据7 FAIL: %s %s' % (k, e)
        print('  %-18s value=None status=%s (未顶替 OK)' % (k, e['status']))
    assert r7['diag']['fallback_used'] == [], r7['diag']['fallback_used']
    print('  fallback_used = [] (默认不顶替 OK)')
    print('  [OK] 判据7 通过')

    # ---------- 判据 8：无副作用（一次一变量） ----------
    print('\n---------- 判据 8：2024/2025 开顶替后 params 逐字不变 ----------')
    for (et, ct, y, ry) in (('GK', 'WL', 2024, 2023), ('GK', 'WL', 2025, 2024),
                            ('GK', 'LS', 2024, 2023), ('GK', 'LS', 2025, 2024)):
        a = params_without_meta(EPC.derive(et, ct, y, ry))
        b = params_without_meta(EPC.derive(et, ct, y, ry, allow_ref_fallback=True))
        sa, sb = (json.dumps(x, sort_keys=True, ensure_ascii=False) for x in (a, b))
        same = sa == sb
        assert same, '判据8 FAIL: %s %s %d' % (et, ct, y)
        print('  %s %s %d->%d 开顶替后逐字不变 = %s' % (et, ct, y, ry, same))
    print('  [OK] 判据8 四组全过')

    # ---------- 判据 10：幂等（顶替路径） ----------
    print('\n---------- 判据 10：幂等（allow_ref_fallback=True 路径） ----------')
    a = EPC.derive('GK', 'WL', 2026, 2025, allow_ref_fallback=True)
    b = EPC.derive('GK', 'WL', 2026, 2025, allow_ref_fallback=True)
    sa = json.dumps(params_without_meta(a), sort_keys=True, ensure_ascii=False)
    sb = json.dumps(params_without_meta(b), sort_keys=True, ensure_ascii=False)
    print('  除 meta.generated_at 外逐字相同 =', sa == sb)
    assert sa == sb, '判据10 FAIL'
    print('  [OK] 判据10 通过')

    print('\n========== 探针完成（全程只读） ==========')


if True:  # 探针经 exec() 载入，__name__ 非 __main__
    main()
