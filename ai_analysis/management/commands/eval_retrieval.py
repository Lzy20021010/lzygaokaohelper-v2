# -*- coding: utf-8 -*-
"""M4-2 CLI：eval_retrieval —— 检索命中率离线评测（🔴 只读观测，不改 rag/ 任何一行）。

用法：
    python manage.py eval_retrieval --cases <CSV> [--out <JSON>] [--report <MD>]
                                    [--limit N] [--configs P1,P2] [--with-known-item]

退出码（词 §4.4）：0 正常完成（指标再低也是 0）；3 CSV 不可用；5 有 case 检索抛异常。

红线自查（词 §五）：不写库；不改 rag/、ai_analysis/services/、settings.py；不调 LLM
（embedding 由 rag.embedding 内部完成，属稠密通道必要成本，不属"调 LLM"）；
不把 null 当 0；不调参美化（candidate_k 取 P1/P2 两档现网值域，见词 §2.8/§4.3）。
"""
import json
import time as _t
from datetime import datetime

from django.core.management.base import BaseCommand

from ai_analysis.evaluation.dataset import EvalFileError, load_cases
from ai_analysis.evaluation.retrieval_eval import CONFIGS, run_eval

REQUIRED_STATEMENT = ('本基线衡量的是**现网检索在「年/类型/类别」三项硬约束下的语义召回**，'
                      '**不可解读为排序算法质量**；分数维度缺失导致的可达率上限见 §4。')
NL = chr(10)


class Command(BaseCommand):
    help = '检索命中率离线评测（P1/P2 双配置 + 结构上限分离 + 确定性双跑）。'

    def add_arguments(self, parser):
        parser.add_argument('--cases', required=True, help='评测集 CSV（🔴 不做默认路径猜测）')
        parser.add_argument('--out', help='JSON 落盘路径')
        parser.add_argument('--report', help='Markdown 报告落盘路径')
        parser.add_argument('--limit', type=int, help='只跑前 N 例（冒烟）')
        parser.add_argument('--configs', default='P1,P2', help='默认 P1,P2')
        parser.add_argument('--with-known-item', action='store_true',
                            help='追加已知项回归（§2.5，默认关）')

    def handle(self, *args, **options):
        try:
            result = load_cases(options['cases'])
        except EvalFileError as e:
            self.stderr.write('[3] CSV 不可用：%s' % e)
            raise SystemExit(3)

        # 词 §八：消费前剔除 unverifiable 的 case_id——期望集不完整时不得当「检索全错」
        unv_ids = sorted({u['case_id'] for u in result.unverifiable})
        cases = [c for c in result.cases if c.case_id not in unv_ids]
        if options['limit']:
            cases = cases[:options['limit']]

        cfg_ids = [s.strip().upper() for s in (options['configs'] or 'P1,P2').split(',') if s.strip()]
        bad = [s for s in cfg_ids if s not in CONFIGS]
        if bad:
            self.stderr.write('[3] 未知配置 %s（可用 P1/P2）' % bad)
            raise SystemExit(3)

        from rag.services.rag_search_service import get_search_service  # 延迟导入：只有 CLI 触达检索层
        searcher = get_search_service()

        wall0 = _t.perf_counter()
        out = run_eval(cases, searcher, configs=cfg_ids,
                       with_known_item=options['with_known_item'])
        out['timing']['total_s'] = round(_t.perf_counter() - wall0, 2)

        sum_ids = sum(len(c.expected_admission_data_ids) for c in cases)
        sum_items = sum(len([p for p in (c.expected_hits or '').split(';') if p.strip()]) for c in cases)
        report = {
            'cases_file': options['cases'],
            'generated_at': datetime.now().astimezone().isoformat(timespec='seconds'),
            'dataset': {'total': result.total, 'scored': len(cases),
                        'skipped_unverifiable': unv_ids,
                        'sum_expected_ids': sum_ids, 'sum_expected_items': sum_items},
            'configs': out['configs_out'],
            'per_case': out['per_case'],
            'breakdown': out['breakdown'],
            'known_item': out['known_item'],
            'timing': out['timing'],
            'determinism': out['determinism'],
            'errors': out['errors'],
        }

        if options['out']:
            with open(options['out'], 'w', encoding='utf-8') as f:
                json.dump(report, f, ensure_ascii=False, indent=2)
        if options['report']:
            with open(options['report'], 'w', encoding='utf-8') as f:
                f.write(self._md(report))

        summary = {k: report[k] for k in ('dataset', 'timing', 'determinism')}
        summary['configs'] = [{'id': c['id'], 'macro': c['macro'],
                               'structure_limit': c['structure_limit']} for c in report['configs']]
        self.stdout.write(json.dumps(summary, ensure_ascii=False))
        for e in report['errors']:
            self.stderr.write('[ERROR] case=%s %s：%s' % (e['case_id'], e['error'], e['stage']))

        raise SystemExit(5 if report['errors'] else 0)

    # ---------------- Markdown 报告（固定 6 节，顺序不可变，词 §4.5） ----------------
    def _md(self, report):
        def pct(v):
            return '-' if v is None else ('%.1f%%' % (100 * v))
        def num(v):
            return 'null' if v is None else ('%.3f' % v)
        det = report['determinism']
        L = []
        L.append('# 报告_M4-2 检索命中率评测 %s' % report['generated_at'])
        L.append('')
        L.append('## 1 结论摘要')
        L.append('')
        L.append('🔴 **%s**' % REQUIRED_STATEMENT)
        L.append('')
        L.append('- 口径声明（词 §2.6/§2.7）：**刻意跳过 LLM 需求解析**（基线须逐位复跑／归因纯净／全链路属 M4-7）；'
                 'criteria 恒为 年/类型/类别 三键，🔴 不加 region（那是院校所在省，会错杀省外志愿）；'
                 '指标一律按 **id 集合**算（期望条目 ≠ id 数，同一「院校|专业|年」可命中多条，W-12 业务事实）；`null`≠0。')
        for c in report['configs']:
            sl = c['structure_limit']
            L.append('- **%s**（candidate_k=%s）：macro recall@100=%s、汇总 reach≈%s、'
                     'hit@100 例数=%d/%d 例（n_scored=%d）；零返回例=%d。'
                     % (c['id'], c['candidate_k'], num(c['macro'].get('recall@100')),
                        pct(sl.get('ratio')), sl['sum_hit_at_max'],
                        c['macro']['n_cases'], c['macro']['n_scored'],
                        c['macro']['zero_result_cases']))
        if det.get('ran'):
            L.append('- 确定性：同进程 %s 双跑 %s（差异例：%s）。'
                     % (det.get('config'), '逐例全等' if det['two_runs_identical'] else '**存在差异**',
                        det['diff_cases'] or '无'))
        L.append('')
        L.append('## 2 逐例表')
        L.append('')
        cfg_ids = [c['id'] for c in report['configs']]
        L.append(r'| case | Y | ET/CT | \|E\| | ' + ' | '.join('%s n_ret' % i for i in cfg_ids)
                 + ' | ' + ' | '.join('%s hit@100 / recall@100 / mrr' % i for i in cfg_ids) + ' |')
        L.append('|---|---|---|---|' + '---|' * (3 * len(cfg_ids)))
        for row in report['per_case']:
            cells = [row['case_id'], str(row['year']), '%s/%s' % (row['exam_type'], row['candidate_type']),
                     str(row['n_expected'])]
            for i in cfg_ids:
                cells.append(str(row[i].get('n_returned', '-')))
            for i in cfg_ids:
                m = row[i]
                cells.append('%s / %s / %s' % (m.get('hit@100', '-'), num(m.get('recall@100')), num(m.get('mrr'))))
            L.append('| ' + ' | '.join(cells) + ' |')
        L.append('')
        L.append('## 3 分层统计')
        for idx, (dim, title) in enumerate(
            (('by_exam_type', '按考试类型'), ('by_year', '按年份'),
             (r'by_size', r'按期望集规模（\|E\|≥50 记 large，间接反映需求清晰度）'),
             ('by_task_type', '按任务类型')), start=1):
            L.append('')
            L.append('### 3.%d %s' % (idx, title))
            L.append('')
            L.append('| 分层 | 配置 | n | n_scored | recall@10 | recall@100 | mrr |')
            L.append('|---|---|---|---|---|---|---|')
            for val, per_cfg in report['breakdown'][dim].items():
                for cid, blk in per_cfg.items():
                    L.append('| %s | %s | %d | %d | %s | %s | %s |'
                             % (val, cid, blk['n_cases'], blk['n_scored'],
                                num(blk.get('recall@10')), num(blk.get('recall@100')), num(blk.get('mrr'))))
        L.append('')
        L.append('## 4 结构上限与能力缺口')
        L.append('')
        L.append(r'`reach`（=recall_c(100)，能力上限口径）逐例：')
        L.append('')
        L.append(r'| case | \|E\| | ' + ' | '.join('%s reach' % c['id'] for c in report['configs'])
                 + ' | size_ratio | zero |')
        L.append('|---|---|' + '---|' * (len(report['configs']) + 2))
        for row in report['per_case']:
            cells = [row['case_id'], str(row['n_expected'])]
            for c in report['configs']:
                cells.append(pct(row[c['id']].get('recall@100')))
            cells += [num(row.get('size_ratio')), str(row.get('zero_result'))]
            L.append('| ' + ' | '.join(cells) + ' |')
        L.append('')
        for c in report['configs']:
            sl = c['structure_limit']
            L.append('- %s 汇总 reach ≈ **%s**（Σ期望 id=%d）'
                     % (c['id'], pct(sl.get('ratio')), sl['sum_expected']))
        L.append('- 🔴 **根因（§2.4）：`criteria` 白名单（`rag/retrieval/sql_recall.py` 的 EQUAL/CONTAINS 键集）没有 '
                 '`lowest_score`/分数区间键**。顾问答案集＝「分数段＋诉求」，而文本相似度与分数段无关 '
                 '⇒ 检索层**结构上**无法承担「按分数段推荐」。可达率低是**约束维度缺失**所致，**不是排序质量**'
                 '（登记 `M4-2-C1`，修复涉 `hybrid/sql_recall/criteria` 三处，须另立项并由 Lzy 决策，本批不修）。')
        L.append('')
        L.append('## 5 确定性与耗时')
        L.append('')
        if det.get('ran') and det['two_runs_identical']:
            L.append('- 双跑逐例 (recall@100, n_returned) **全等**（two_runs_identical=true）。')
        elif det.get('ran'):
            L.append('- 🔴 双跑存在差异 ⇒ diff_cases=%s；这是发现不是失败，退出码仍 0（词 §4.6）。' % det['diff_cases'])
        else:
            L.append('- 本批未执行双跑。')
        t = report['timing']
        L.append('- 耗时：cold 首检索 %ss（含 Milvus 连接+jieba+首次 embedding），warm 均值 %ss，总 %ss。'
                 '（词 §2.1：首跑 7.11s、二跑 0.41s 而序列相同 ⇒ 快是连接热，不是缓存短路；VERIFY-38 反向应用）'
                 % (t['cold_first_case_s'], t['warm_mean_s'], t['total_s']))
        L.append('')
        L.append('## 6 已知项回归')
        L.append('')
        ki = report['known_item']
        if not ki['enabled']:
            L.append('- 本批**未启用**（默认关）。原因（§2.5）：查询串自带答案院校/专业全名，属**自我实现**，'
                     '只能证明通道可用（功能回归），不能当质量分。需 `--with-known-item` 开启，报告将保留 caveat。')
        else:
            L.append('- 已启用：n=%d，hit@1=%s，MRR=%s。⚠️ %s（不作质量分）'
                     % (ki['n'], num(ki['hit@1']), num(ki['mrr']), ki['caveat']))
        L.append('')
        return NL.join(L) + NL
