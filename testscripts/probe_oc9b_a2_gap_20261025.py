# -*- coding: utf-8 -*-
"""M4-3-OC-9b A′ 补笔探针（只读）：ve_pub_low_score 增 gap_trimmed 候选口径。

覆盖：
  - 判据 1-4：2023/2024/2025 的 gap_trimmed / excluded_values / gap_cut_at
  - 判据 5-7：主值、school_min/p5_trimmed 零漂移；gap_threshold 恒 40
  - 判据 8：最大间隙规则（2023 得 450，非「首个超阈值间隙」的 307）
  - 判据 9：阈值稳健性（运行时把 LOW_TAIL_GAP_THRESHOLD 临时改为 9 / 139 各跑一次，再改回 40）
  - 判据 10：其他派生值 8 组零漂移（GK/LS、GK/WL、VE/GS、VE/GL × 2024/2025）
  - 判据 11：A 段功能不回退（pop_only 四组 + allow_ref_fallback 顶替 7 键）

红线：全程只读（不含任何 ORM 写方法调用）；常量只在进程内存中临时改，磁盘文件始终为 40。
跑法：
  /d/ProgramData/anaconda3/envs/gaokao_v2_env/python.exe manage.py shell -c \
    "exec(open('testscripts/probe_oc9b_a2_gap_20261025.py', encoding='utf-8').read())"
"""
import os
import sys

sys.path.insert(0, r'E:/Django/LzyGaokaoHelper-v2')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'LzyGaokaoHelper.settings')
import django  # noqa: E402

django.setup()

from ai_analysis.services import ExamParamCalculator as epc_mod  # noqa: E402
from ai_analysis.services.ExamParamCalculator import ExamParamCalculator as EPC  # noqa: E402
from core_data.models import AdmissionData  # noqa: E402


def main():
    print('========== M4-3-OC-9b A′ 探针（gap_trimmed 候选口径，只读） ==========')
    print('LOW_TAIL_GAP_THRESHOLD(磁盘) =', epc_mod.LOW_TAIL_GAP_THRESHOLD)

    # ---------- 判据 1-7：三年 alt 全字段 ----------
    print('\n---------- 判据 1-7：VE GS 2023/2024/2025 ----------')
    expect = {
        2023: dict(value=242, school_min=242, p5=511, gt=450,
                   excl=[242.0, 307.0, 310.0], cut=[310.0, 450.0]),
        2024: dict(value=566, school_min=566, p5=584, gt=566,
                   excl=[], cut=None),
        2025: dict(value=584, school_min=584, p5=597, gt=584,
                   excl=[], cut=None),
    }
    for y, e in expect.items():
        r = EPC.derive('VE', 'GS', y, y - 1)
        p = r['params']['ve_pub_low_score']
        a = p['alt']
        ok5 = (p['value'] == e['value'] and p['status'] == 'computed')
        ok6 = (a['school_min'] == e['school_min'] and a['p5_trimmed'] == e['p5'])
        ok14 = (a['gap_trimmed'] == e['gt'] and a['excluded_values'] == e['excl']
                and a['gap_cut_at'] == e['cut'])
        ok7 = (a['gap_threshold'] == 40)
        print('  %d | value=%s/%s | school_min=%s p5=%s | gt=%s excl=%s cut=%s | th=%s | %s'
              % (y, p['value'], p['status'], a['school_min'], a['p5_trimmed'],
                 a['gap_trimmed'], a['excluded_values'], a['gap_cut_at'],
                 a['gap_threshold'],
                 'PASS' if (ok5 and ok6 and ok14 and ok7) else 'FAIL'))
        assert ok5, '判据5 FAIL %d' % y
        assert ok6, '判据6 FAIL %d' % y
        assert ok14, '判据1-4 FAIL %d' % y
        assert ok7, '判据7 FAIL %d' % y
    print('  [PASS] 判据1-7')

    # ---------- 判据 8：最大间隙规则（2023 实数据） ----------
    print('\n---------- 判据 8：最大间隙规则生效（2023 得 450 非 307） ----------')
    qs = (AdmissionData.objects
          .filter(admission_major__admission_code__exam_type='VE',
                  admission_major__candidate_type='GS',
                  admission_major__admission_code__admission_year=2023,
                  admission_major__admission_code__university__school_nature='PU'))
    lows, _ = EPC._collect(qs, 'lowest_score', positive=True)
    lows_sorted = sorted(lows)
    gaps = [round(lows_sorted[i + 1] - lows_sorted[i], 2) for i in range(len(lows_sorted) - 1)]
    max_gap = max(gaps)
    k = gaps.index(max_gap)  # 并列取最靠左
    print('  命中行数 =', len(lows_sorted))
    print('  前三间隙 =', gaps[:3])
    print('  最大间隙 =', max_gap, '@ [%s, %s] (k=%d)' % (lows_sorted[k], lows_sorted[k + 1], k))
    r8 = EPC.derive('VE', 'GS', 2023, 2022)
    gt8 = r8['params']['ve_pub_low_score']['alt']['gap_trimmed']
    print('  gap_trimmed =', gt8, '（若按「首个超阈值间隙」实现会得 307；实际要求 450）')
    assert gt8 == 450, '判据8 FAIL: 得到 %s（应 450，证明用的是最大间隙而非首个超阈值间隙）' % gt8
    assert max_gap == 140 and gaps[0] == 65, (max_gap, gaps[0])
    print('  [PASS] 判据8')

    # ---------- 判据 9：阈值稳健性（进程内存临时改，磁盘不变） ----------
    print('\n---------- 判据 9：阈值稳健性（临时 9 / 139 → 改回 40） ----------')
    for th in (9, 139):
        epc_mod.LOW_TAIL_GAP_THRESHOLD = th
        got = {y: EPC.derive('VE', 'GS', y, y - 1)['params']['ve_pub_low_score']['alt']['gap_trimmed']
               for y in (2023, 2024, 2025)}
        print('  th=%d -> 2023/2024/2025 gap_trimmed = %s' % (th, got))
        assert got == {2023: 450, 2024: 566, 2025: 584}, '判据9 FAIL @ th=%d' % th
    epc_mod.LOW_TAIL_GAP_THRESHOLD = 40
    got40 = {y: EPC.derive('VE', 'GS', y, y - 1)['params']['ve_pub_low_score']['alt']['gap_trimmed']
             for y in (2023, 2024, 2025)}
    print('  改回 40 ->', got40)
    assert got40 == {2023: 450, 2024: 566, 2025: 584}, '判据9 FAIL @ 改回40'
    print('  [PASS] 判据9（常量已改回 40；磁盘文件未改动，见 grep 证据）')

    # ---------- 判据 10：其他派生值 8 组零漂移 ----------
    print('\n---------- 判据 10：其他派生值 8 组零漂移（对照 A 段交付值） ----------')
    snapshot = {
        ('GK', 'WL', 2024): {'fj_pu_plan': 23548, 'jc_plan_total': 47349, 'k_conversion': 0.09673},
        ('GK', 'WL', 2025): {'fj_pu_plan': 27917, 'jc_plan_total': 59360, 'k_conversion': 0.108504},
        ('GK', 'LS', 2024): {'fj_pu_plan': 7710, 'jc_plan_total': 15891, 'k_conversion': 0.01465},
        ('GK', 'LS', 2025): {'fj_pu_plan': 8009, 'jc_plan_total': 16226, 'k_conversion': -0.014856},
        ('VE', 'GS', 2024): {'ve_pub_avg_score': 618.51, 've_priv_low_score': 220},
        ('VE', 'GS', 2025): {'ve_pub_avg_score': 639.9, 've_priv_low_score': 220},
        ('VE', 'GL', 2024): {'ve_pub_avg_score': None, 've_priv_low_score': None,
                             'fj_pu_plan': None, 'jc_plan_total': None, 'k_conversion': None},
        ('VE', 'GL', 2025): {'ve_pub_avg_score': None, 've_priv_low_score': None,
                             'fj_pu_plan': None, 'jc_plan_total': None, 'k_conversion': None},
    }
    for (et, ct, y), exp in snapshot.items():
        r = EPC.derive(et, ct, y, y - 1)
        for k, v in exp.items():
            p = r['params'][k]
            ok = (p['value'] == v) and (p['status'] == ('computed' if v is not None else 'unavailable'))
            print('  %s %s %d %-18s value=%s status=%s | %s'
                  % (et, ct, y, k, p['value'], p['status'], 'PASS' if ok else 'FAIL'))
            assert ok, '判据10 FAIL: %s %s %d %s' % (et, ct, y, k)
    print('  [PASS] 判据10（8 组）')

    # ---------- 判据 11：A 段功能不回退 ----------
    print('\n---------- 判据 11：A 段功能不回退 ----------')
    pop = {('GK', 'WL', 2023): 0.19031, ('GK', 'LS', 2023): -0.175638,
           ('GK', 'WL', 2026): 0.016757, ('GK', 'LS', 2026): 0.101308}
    for (et, ct, y), exp in pop.items():
        p = EPC.derive(et, ct, y, y - 1)['params']['k_conversion']
        ok = (p['value'] == exp and p['status'] == 'needs_mark' and p.get('k_mode') == 'pop_only')
        print('  %s %s %d k_conv=%s/%s k_mode=%s | %s' % (et, ct, y, p['value'], p['status'],
                                                          p.get('k_mode'), 'PASS' if ok else 'FAIL'))
        assert ok, '判据11 FAIL pop_only %s %s %d' % (et, ct, y)
    fb_gk = EPC.derive('GK', 'WL', 2026, 2025, allow_ref_fallback=True)['params']
    for k, exp in (('benke_line_score', 441), ('benke_line_rank', 119155),
                   ('jc_plan_total', 59360), ('fj_pu_plan', 27917)):
        e = fb_gk[k]
        ok = (e['value'] == exp and e['status'] == 'needs_mark' and e.get('source_year') == 2025)
        print('  GK WL 2026 %-18s value=%s status=%s sy=%s | %s'
              % (k, e['value'], e['status'], e.get('source_year'), 'PASS' if ok else 'FAIL'))
        assert ok, '判据11 FAIL fallback GK %s' % k
    fb_ve = EPC.derive('VE', 'GS', 2026, 2025, allow_ref_fallback=True)['params']
    for k, exp in (('ve_pub_avg_score', 639.9), ('ve_pub_low_score', 584),
                   ('ve_priv_low_score', 220)):
        e = fb_ve[k]
        ok = (e['value'] == exp and e['status'] == 'needs_mark' and e.get('source_year') == 2025)
        print('  VE GS 2026 %-18s value=%s status=%s sy=%s | %s'
              % (k, e['value'], e['status'], e.get('source_year'), 'PASS' if ok else 'FAIL'))
        assert ok, '判据11 FAIL fallback VE %s' % k
    print('  [PASS] 判据11（pop_only 4 组 + FALLBACK_KEYS 7 键）')

    print('\n========== 探针完成（全程只读；常量已改回 40） ==========')


if True:  # 探针经 exec() 载入，__name__ 非 __main__
    main()
