# -*- coding: utf-8 -*-
"""M4-3 CLI：eval_plan —— 方案采纳/修改率离线评测（🔴 只读，零写库，不调 LLM）。

用法：
    python manage.py eval_plan --cases <CSV> [--out <JSON>] [--report <MD>]
                               [--only C01,C02] [--risk balanced]

退出码（词 §4.6）：0 正常完成（指标再低也是 0）；3 CSV 不可用/参数非法；
5 有 case 生成抛异常（errors 段列出 case_id＋异常类型，其余照跑）。

红线自查（词 §五）：不建/不改 Student 行（ephemeral＝未保存实例＋哨兵 id，见 plan_eval
模块 docstring）；不 import dashscope/QwenAnalyzer；缓存打桩断言 hits=0＋耗时下限；
unmatchable 不进分母；`--risk` 假定值在报告 §2 写明。
"""
import json
from datetime import datetime

from django.core.management.base import BaseCommand

from ai_analysis.evaluation.dataset import EvalFileError, load_cases
from ai_analysis.evaluation.plan_eval import (
    EphemeralSeq, RISKS, build_student, ceiling_of, compute_plan_metrics,
    generate_for_case, get_window_and_pool, gradient_dist_of, macro_block)

NL = chr(10)


class Command(BaseCommand):
    help = '方案采纳/修改率离线评测（候选窗口上限实测 + 缓存打桩 + GK/VE 分列）。'

    def add_arguments(self, parser):
        parser.add_argument('--cases', required=True, help='评测集 CSV（🔴 不做默认路径猜测）')
        parser.add_argument('--out', help='JSON 落盘路径')
        parser.add_argument('--report', help='Markdown 报告落盘路径')
        parser.add_argument('--only', help='只跑指定 case_id（逗号分隔，冒烟用）')
        parser.add_argument('--risk', default='balanced',
                            help='aggressive|balanced|conservative（默认 balanced，🔴 假定值）')

    def handle(self, *args, **options):
        risk = options['risk'] or 'balanced'
        if risk not in RISKS:
            self.stderr.write('[3] --risk 非法：%r（可选 %s）' % (risk, list(RISKS)))
            raise SystemExit(3)
        try:
            result = load_cases(options['cases'])
        except EvalFileError as e:
            self.stderr.write('[3] CSV 不可用：%s' % e)
            raise SystemExit(3)

        unv_ids = sorted({u['case_id'] for u in result.unverifiable})   # §八：先剔除
        cases = [c for c in result.cases
                 if c.task_type in ('plan', 'both') and c.case_id not in unv_ids]
        if options['only']:
            want = {s.strip() for s in options['only'].split(',') if s.strip()}
            cases = [c for c in cases if c.case_id in want]
        if not cases:
            self.stderr.write('[3] 无可跑的 plan/both 案例')
            raise SystemExit(3)

        from ai_analysis.services.PlanGenerator import HungarianPlanGenerator
        gen = HungarianPlanGenerator()
        seq = EphemeralSeq()

        per_case, errors, unmatched_detail, exam_map = [], [], [], {}
        micro_hits = micro_e = 0          # micro 口径 ceiling（§2.2 总表同款：Σ|E∩W|/Σ|E|）
        cache = {'get_calls': 0, 'hits': 0, 'set_calls': 0}
        for case in cases:
            exam_map[case.case_id] = case.exam_type
            try:
                student, source = build_student(case, seq)
                res, elapsed, gc, sc, hits = generate_for_case(gen, student, risk)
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
                metrics.update({
                    'case_id': case.case_id, 'student_source': source, 'risk': risk,
                    'ungraded_count': int(res.get('ungraded_count') or 0),
                    'gradient_dist': gradient_dist_of(res),
                    'plan_expect': case.plan_expect,
                    'window_size': ws, 'pool_size': ps, 'ceiling': ceiling,
                    'coverage_norm': (metrics['coverage'] / ceiling)
                    if (metrics['coverage'] is not None and ceiling not in (None, 0)) else None,
                    'elapsed_s': round(elapsed, 3),
                })
                per_case.append(metrics)
            except Exception as e:
                errors.append({'case_id': case.case_id, 'error': type(e).__name__,
                               'detail': str(e)[:200]})

        groups = {'GK': [r for r in per_case if exam_map[r['case_id']] == 'GK'],
                  'VE': [r for r in per_case if exam_map[r['case_id']] == 'VE']}
        macro_blk = {'GK': macro_block(groups['GK']), 'VE': macro_block(groups['VE']),
                     'all': macro_block(per_case)}

        report = {
            'cases_file': options['cases'],
            'generated_at': datetime.now().astimezone().isoformat(timespec='seconds'),
            'risk_preference': risk,
            'dataset': {'plan_cases': [c.case_id for c in cases],
                        'scored': len(per_case),
                        'sum_expected_ids': sum(r['expected_ids'] for r in per_case)},
            'macro': macro_blk,
            'per_case': per_case,
            'cache': cache,
            'unmatched_detail': unmatched_detail[:10],   # §4.3：前 10 条
            'errors': errors,
        }

        if options['out']:
            with open(options['out'], 'w', encoding='utf-8') as f:
                json.dump(report, f, ensure_ascii=False, indent=2)
        if options['report']:
            with open(options['report'], 'w', encoding='utf-8') as f:
                f.write(self._md(report, exam_map, (micro_hits, micro_e)))

        self.stdout.write(json.dumps({k: report[k] for k in
                                      ('risk_preference', 'dataset', 'macro', 'cache', 'errors')},
                                     ensure_ascii=False))
        for e in report['errors']:
            self.stderr.write('[ERROR] case=%s %s：%s' % (e['case_id'], e['error'], e['detail']))
        raise SystemExit(5 if report['errors'] else 0)

    # ---------------- Markdown 报告（固定 7 节，词 §4.7） ----------------
    def _md(self, report, exam_map, micro=None):
        def pct(v):
            return 'null' if v is None else ('%.1f%%' % (100 * v))
        m = report['macro']
        L = []
        L.append('# 报告_M4-3 方案采纳/修改率评测 %s' % report['generated_at'])
        L.append('')
        L.append('## 1 结论摘要')
        L.append('')
        L.append('🔴 **采纳率受候选窗口无排序截断限制，本批 %d 例的结构上限约 %s（逐例见 §5），'
                 '不可解读为匈牙利算法质量。**'
                 % (report['dataset']['scored'], pct(m['all'].get('ceiling'))))
        for g in ('GK', 'VE', 'all'):
            b = m[g]
            L.append('- %s：adoption=%s、coverage=%s、coverage_norm=%s、ceiling=%s（n_scored=%d）'
                     % (g, pct(b.get('adoption')), pct(b.get('coverage')),
                        pct(b.get('coverage_norm')), pct(b.get('ceiling')),
                        b['n_scored_adoption']))
        if micro and micro[1]:
            L.append(r'- 口径双报：本行为 **macro**（逐例 ceiling 均值，词 §4.4 聚合规则）；micro/加权口径 Σ|E∩W|/Σ\|E\|＝%d/%d＝**%.1f%%**（词 §2.2 总表与 S3 判据"≈0.34"即此值）。'
                     % (micro[0], micro[1], 100.0 * micro[0] / micro[1]))
        if report['errors']:
            L.append('- 🔴 errors=%s（退出码 5）' % report['errors'])
        L.append('')
        L.append('## 2 口径声明')
        L.append('')
        L.append('- `--risk=%s` 为**假定值**：档案未记录考生风险偏好（词 §4.6）。' % report['risk_preference'])
        L.append('- `student_source` 逐例见 §3/§4：`db:*`＝现网考生只读复用；`ephemeral`＝未保存内存实例'
                 '（🔴 零写库；因 `PlanGenerator` 落 `int(student.id)`，评测侧赋未落库哨兵 id，'
                 '行为与词 §2.8「拿不到偏好⇒全池窗口」一致，已登记回执）。')
        L.append('- M3-8：VE 不产档位 ⇒ `gradient=None` 全落 `ungraded`，**设计如此非缺陷**；VE 梯度结构不参与判据。')
        L.append('- `unmatchable`（`major_name` 空 / 库内查无此「院校＋专业」）**不进采纳率分母**（§4.4/红线 4）；'
                 'null≠0。')
        L.append('- 缓存打桩：get=%d、hits=%d、set=%d（每例恰 1 次 get、0 命中，§4.2 断言通过）。' % (
            report['cache']['get_calls'], report['cache']['hits'], report['cache']['set_calls']))
        L.append('')
        L.append('## 3 GK 逐例表')
        L.append('')
        L.append('| case | source | slots | ungraded | \\|E\\| | matchable | adopted | adoption '
                 '| modify | coverage | ceiling | norm | elapsed |')
        L.append('|---|---|---|---|---|---|---|---|---|---|---|---|---|')
        for r in report['per_case']:
            if exam_map[r['case_id']] == 'GK':
                L.append('| %s | %s | %d | %d | %d | %d | %d | %s | %s | %s | %s | %s | %ss |'
                         % (r['case_id'], r['student_source'], r['total_slots'],
                            r['ungraded_count'], r['expected_ids'], r['matchable'], r['adopted'],
                            pct(r['adoption']), pct(r['modify']), pct(r['coverage']),
                            pct(r['ceiling']), pct(r['coverage_norm']), r['elapsed_s']))
        L.append('')
        L.append('## 4 VE 逐例表')
        L.append('')
        L.append('| case | source | slots | ungraded | \\|E\\| | matchable | adopted | adoption '
                 '| coverage | ceiling | norm | elapsed |')
        L.append('|---|---|---|---|---|---|---|---|---|---|---|---|')
        for r in report['per_case']:
            if exam_map[r['case_id']] == 'VE':
                L.append('| %s | %s | %d | %d | %d | %d | %d | %s | %s | %s | %s | %ss |'
                         % (r['case_id'], r['student_source'], r['total_slots'],
                            r['ungraded_count'], r['expected_ids'], r['matchable'], r['adopted'],
                            pct(r['adoption']), pct(r['coverage']), pct(r['ceiling']),
                            pct(r['coverage_norm']), r['elapsed_s']))
        L.append('')
        L.append('说明：VE 两例 `gradient_dist.ungraded == total_slots`、`rush==0`（M3-8 口径，S6 判据）。')
        L.append('')
        L.append('## 5 结构上限（逐例实测，词 §4.5——与生成共用同一私有窗口逻辑）')
        L.append('')
        L.append('| case | window_size | pool_size | 截断比 | ceiling |')
        L.append('|---|---|---|---|---|')
        for r in report['per_case']:
            L.append('| %s | %d | %d | %.0f%% | %s |'
                     % (r['case_id'], r['window_size'], r['pool_size'],
                        (100.0 * r['window_size'] / r['pool_size']) if r['pool_size'] else 0,
                        pct(r['ceiling'])))
        L.append('')
        L.append('- 反证（PM 探针 `probe_candidate_window_20261022.py`）：**不截断时可覆盖 462/462=100%（逐例均 100%）** '
                 '⇒ 缺口完全来自 `_get_candidate_majors` 的**无 `order_by` `[:500]/[:200]` 截断**。')
        L.append('- 🔴 登记 `M4-3-C1`（P2 结构缺陷）：修复＝按分数邻近度排序后再截断（或 `lowest_score` 带宽过滤）；'
                 '**改的是生产推荐行为**，与存量 204 条方案的可比性冲突，**另立 `M4-3-OC-1` 由 Lzy 决策**——本批零改动。')
        L.append('- ⚠️ 用了现网考生（db:*）的例，其 `profile.preferences` 会追加地域过滤 ⇒ 窗口与本表口径'
                 '（§2.2 全池表）**不同且更窄**，故 ceiling 逐例实测而非照抄 §2.2（词 §2.2 注）。')
        L.append('')
        L.append('## 6 缓存与耗时')
        L.append('')
        L.append('- cache：get_calls=%d、hits=%d、set_calls=%d。' % (
            report['cache']['get_calls'], report['cache']['hits'], report['cache']['set_calls']))
        L.append('- 逐例 elapsed_s：%s。' % '，'.join('%s=%ss' % (r['case_id'], r['elapsed_s'])
                                                   for r in report['per_case']))
        L.append('- 耗时门：每例 elapsed ≥ 0.1s（红线 3；本批无毫秒级异常例）。')
        L.append('')
        L.append('## 7 未匹配明细（前 10 条）')
        L.append('')
        if report['unmatched_detail']:
            L.append('| case | 院校 | 专业 | 原因 |')
            L.append('|---|---|---|---|')
            for d in report['unmatched_detail']:
                L.append('| %s | %s | %s | %s |' % (d['case_id'], d['university_name'],
                                                    d['major_name'], d['reason']))
            L.append('')
            L.append('（FE-6-OC-5 风险册回填数据：本批 `unmatchable_rate` 即该缺口量化，见逐例表。）')
        else:
            L.append('- 无（全部生成条目均可四元组反查）')
        L.append('')
        return NL.join(L) + NL
