# -*- coding: utf-8 -*-
"""M4-3-OC-7 探针（只读）：重固化 M4-3 方案评测基线（O6-a/O7/OC-4 之后）。

零源码改动、零写库。复用 ai_analysis.evaluation.plan_eval 的既有函数
（load_cases / build_student / generate_for_case / compute_plan_metrics /
 ceiling_of / macro_block），不重写任何公式。

C08/C09 走 M4-3-OC-4 的「内存 setattr manual_eq_score」注入（C08='605'、C09='628'），
🔴 绝不持久化；跑完自证库内 Student(pk=2).manual_eq_score 仍为 None。

输出：结果 JSON 写往环境变量 OC7_OUT（未设置则落 logs/_oc7_run1.json 便于沙箱预跑）。

跑法（连跑两次，中间清缓存）：
    $env:OC7_OUT='F:\\...\\_oc7_run1.json'
    & D:/ProgramData/anaconda3/envs/gaokao_v2_env/python.exe manage.py shell -c \
        "exec(open('testscripts/probe_oc7_baseline_20261025.py', encoding='utf-8').read())"
    # 清缓存后再跑 run2
"""
import hashlib
import json
import os
import sys
import time

sys.path.insert(0, r'E:/Django/LzyGaokaoHelper-v2')
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'LzyGaokaoHelper.settings')
import django  # noqa: E402

django.setup()

from ai_analysis.evaluation.dataset import load_cases  # noqa: E402
from ai_analysis.evaluation.plan_eval import (  # noqa: E402
    EphemeralSeq, build_student, ceiling_of, compute_plan_metrics,
    generate_for_case, get_window_and_pool, macro_block)
from ai_analysis.services.PlanGenerator import HungarianPlanGenerator  # noqa: E402
from workflow.models import Student  # noqa: E402

CSV = (r'F:\计算机综合文档\软件开发与项目管理\S-2026-Lzy高招咨询业务智能平台v2'
       r'\05_测试与质量\评测集_M4-1\cases_20261022.csv')
MANUAL_EQ = {'C08': '605', 'C09': '628'}      # M4-3-OC-4 定案录入值（Lzy 裁决：取原案例分数）
RISK = 'balanced'
TIERS = ('rush', 'stable', 'safe', 'pillow')


def _fmt(v):
    return 'null' if v is None else ('%.1f%%' % (100 * v))


def gradient_dist_4(result):
    dist = {k: (result.get('gradient_distribution') or {}).get(k, {}).get('count', 0)
            for k in TIERS}
    dist['ungraded'] = int(result.get('ungraded_count') or 0)
    return dist


def run_once():
    t_start = time.time()
    loaded = load_cases(CSV)
    unv_ids = sorted({u['case_id'] for u in loaded.unverifiable})
    cases = [c for c in loaded.cases
             if c.task_type in ('plan', 'both') and c.case_id not in unv_ids]
    gen = HungarianPlanGenerator()
    seq = EphemeralSeq()

    per_case, errors, unmatched_detail = [], [], []
    exam_map = {}
    micro_hits = micro_e = 0
    cache = {'get_calls': 0, 'hits': 0, 'set_calls': 0}

    student_before = Student.objects.count()

    for case in cases:
        exam_map[case.case_id] = case.exam_type
        try:
            student, source = build_student(case, seq)
            if case.case_id in MANUAL_EQ:
                # 🔴 仅内存 setattr，绝不持久化；C08 对应 Student(pk=2)，库内必须保持 NULL
                setattr(student, 'manual_eq_score', MANUAL_EQ[case.case_id])
            res, elapsed, gc, sc, hits = generate_for_case(gen, student, RISK)
            cache['get_calls'] += gc
            cache['set_calls'] += sc
            cache['hits'] += hits
            metrics, detail = compute_plan_metrics(case, res.get('optimal_plan') or [])
            unmatched_detail.extend(detail)
            ws, ps, Window_c, _prefs = get_window_and_pool(gen, student)
            ceiling = ceiling_of(case.expected_admission_data_ids, Window_c)
            if case.expected_admission_data_ids:
                micro_hits += len(set(case.expected_admission_data_ids) & Window_c)
                micro_e += len(case.expected_admission_data_ids)
            td = res.get('tier_anchor_debug') or {}
            extra = {
                'case_id': case.case_id,
                'student_source': source,
                'risk': RISK,
                'ungraded_count': int(res.get('ungraded_count') or 0),
                'gradient_dist': gradient_dist_4(res),
                'tier': {
                    'target_tier': td.get('target_tier'),
                    'delta_safe_min': td.get('delta_safe_min'),
                    'degraded': td.get('degraded'),
                    'y_ref': td.get('y_ref'),
                    'anchor_weak': td.get('anchor_weak'),
                },
                'plan_expect': case.plan_expect,
                'window_size': ws,
                'pool_size': ps,
                'ceiling': ceiling,
                'coverage_norm': (metrics['coverage'] / ceiling)
                if (metrics['coverage'] is not None and ceiling not in (None, 0)) else None,
                'elapsed_s': round(elapsed, 3),
            }
            metrics = {**metrics, **extra}
            per_case.append(metrics)
        except Exception as e:  # noqa: BLE001
            errors.append({'case_id': case.case_id, 'error': type(e).__name__,
                           'detail': str(e)[:200]})

    groups = {'GK': [r for r in per_case if exam_map[r['case_id']] == 'GK'],
              'VE': [r for r in per_case if exam_map[r['case_id']] == 'VE']}
    macro_blk = {'GK': macro_block(groups['GK']),
                 'VE': macro_block(groups['VE']),
                 'all': macro_block(per_case)}

    # 🔴 零写库自证：学生表行数不变 + C08(db:2) 的 manual_eq_score 在库内仍为 None
    student_after = Student.objects.count()
    s2_eq = Student.objects.get(pk=2).manual_eq_score

    report = {
        'task': 'M4-3-OC-7',
        'head_commit': '39b6182',
        'generated_at': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
        'risk_preference': RISK,
        'dataset': {
            'plan_cases': [c.case_id for c in cases],
            'scored': len(per_case),
            'sum_expected_ids': sum(r['expected_ids'] for r in per_case),
        },
        'macro': macro_blk,
        'per_case': per_case,
        'cache': cache,
        'micro': {'hits': micro_hits, 'expected': micro_e,
                  'ceiling': (micro_hits / micro_e) if micro_e else None},
        'unmatched_detail': unmatched_detail[:10],
        'errors': errors,
        'zero_write': {
            'student_before': student_before,
            'student_after': student_after,
            'student2_manual_eq_score': s2_eq,
        },
        'elapsed_total_s': round(time.time() - t_start, 3),
    }
    return report


def main():
    print('========== M4-3-OC-7 重固化方案评测基线 · 探针（只读） ==========')
    print('risk =', RISK, '| cases_csv =', CSV)

    report = run_once()

    print('\n---------- 逐例摘要 ----------')
    for r in report['per_case']:
        g = r['gradient_dist']
        t = r['tier']
        print('  %s %-4s slots=%d E=%d adopt=%s ceil=%s norm=%s ungraded=%d '
              '四档=%d/%d/%d/%d 目标=%s dsm=%s degraded=%s y_ref=%s' % (
                  r['case_id'], r['student_source'], r['total_slots'], r['expected_ids'],
                  _fmt(r['adoption']), _fmt(r['ceiling']), _fmt(r['coverage_norm']),
                  r['ungraded_count'], g['rush'], g['stable'], g['safe'], g['pillow'],
                  t['target_tier'], t['delta_safe_min'], t['degraded'], t['y_ref']))

    print('\n---------- 三段 macro ----------')
    for gname, b in report['macro'].items():
        print('  %-3s adoption=%s coverage=%s norm=%s ceiling=%s (n=%d)'
              % (gname, _fmt(b.get('adoption')), _fmt(b.get('coverage')),
                 _fmt(b.get('coverage_norm')), _fmt(b.get('ceiling')),
                 b['n_scored_adoption']))
    m = report['micro']
    print('  micro Σ|E∩W|/Σ|E| = %d/%d = %s' % (m['hits'], m['expected'], _fmt(m['ceiling'])))

    print('\n---------- 零写库自证 ----------')
    z = report['zero_write']
    print('  Student count %d -> %d | C08(db:2) manual_eq_score = %r'
          % (z['student_before'], z['student_after'], z['student2_manual_eq_score']))
    assert z['student_before'] == z['student_after'], '学生表行数变化 ⇒ 写库！'
    assert z['student2_manual_eq_score'] is None, 'C08(db:2) manual_eq_score 被落库！'

    out = os.environ.get('OC7_OUT') or os.path.join(
        r'E:/Django/LzyGaokaoHelper-v2/logs', '_oc7_run1.json')
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    # md5（除 generated_at 与逐例 elapsed_s 外，用于两跑一致性）
    def _stable(o):
        if isinstance(o, dict):
            return {k: _stable(v) for k, v in o.items()
                    if k not in ('generated_at', 'elapsed_s', 'elapsed_total_s')}
        if isinstance(o, list):
            return [_stable(x) for x in o]
        return o
    stable = json.dumps(_stable(report), sort_keys=True, ensure_ascii=False).encode('utf-8')
    md5 = hashlib.md5(stable).hexdigest()

    print('\n---------- 产物 ----------')
    print('  out =', out)
    print('  md5 (除 generated_at/elapsed_s) =', md5)
    print('  errors =', report['errors'])
    print('  unmatchable 明细条数 =', len(report['unmatched_detail']))
    print('\n========== 探针完成（全程只读） ==========')


if True:  # 探针经 exec() 载入，__name__ 非 __main__
    main()
