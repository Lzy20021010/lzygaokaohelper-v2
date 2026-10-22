# -*- coding: utf-8 -*-
"""M4-1a CLI：validate_eval_cases —— 评测集 CSV 空跑校验（🔴 只读，零写库）。

用法：
    python manage.py validate_eval_cases --file <CSV路径> [--report <JSON输出路径>] [--strict]

退出码（词 §4.5，必须区分，不能一律 0）：
    0 全部通过；1 存在 schema 校验错误（V1–V19）；2 schema 全过但存在 unverifiable；
    3 文件不存在 / 无法解析（含编码错）。

--strict（把 unverifiable 也视为失败）按词表逐字实现：退出码表本身已把「仅
unverifiable」隔离为 2，strict 下该情形同样非 0；差异体现在汇总行措辞（WARNING→ERROR），
已在回执向 PM 登记待裁决（词未给 strict 专属码位）。

红线自查（词 §五）：不建 Student、不 import dashscope/QwenAnalyzer、无反查模糊匹配。
"""
import json
import os

from django.core.management.base import BaseCommand

from ai_analysis.evaluation.dataset import EvalFileError, build_report, load_cases


class Command(BaseCommand):
    help = '评测集 CSV 结构校验 + expected_hits 反查候选集（只读空跑，供 PM 交付后验收）。'

    def add_arguments(self, parser):
        parser.add_argument('--file', required=True, help='CSV 路径（🔴 不做默认路径猜测）')
        parser.add_argument('--report', help='JSON 报告落盘路径（可选）')
        parser.add_argument('--strict', action='store_true',
                            help='把 unverifiable 也视为失败')

    def handle(self, *args, **options):
        path = options['file']
        try:
            result = load_cases(path, strict=options['strict'])
        except EvalFileError as e:
            self.stderr.write('[3] 文件错误：%s' % e)
            raise SystemExit(3)

        report = build_report(result)
        if options['report']:
            try:
                parent = os.path.dirname(options['report'])
                if parent:
                    os.makedirs(parent, exist_ok=True)
                with open(options['report'], 'w', encoding='utf-8') as f:
                    json.dump(report, f, ensure_ascii=False, indent=2)
            except OSError as e:
                self.stderr.write('[3] 报告无法落盘：%s' % e)
                raise SystemExit(3)

        n_err, n_unv = len(result.schema_errors), len(result.unverifiable)
        self.stdout.write(json.dumps({
            'total': report['total'], 'cases_built': len(result.cases),
            'schema_errors': n_err, 'unverifiable': n_unv,
            'counts': report['counts'], 'coverage': report['coverage'],
        }, ensure_ascii=False))
        for e in result.schema_errors:
            self.stderr.write('[%s] case=%s %s' % (e['rule'], e['case_id'], e['detail']))
        for u in result.unverifiable:
            tag = 'ERROR' if options['strict'] else 'WARNING'
            self.stdout.write('[%s] unverifiable case=%s hit=%s：%s'
                              % (tag, u['case_id'], u['hit'], u['reason']))

        if n_err:
            raise SystemExit(1)
        if n_unv:
            raise SystemExit(2)
        self.stdout.write(self.style.SUCCESS('OK：%d 行全部通过（schema + 反查）' % report['total']))
        raise SystemExit(0)
