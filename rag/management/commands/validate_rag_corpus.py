# rag/management/commands/validate_rag_corpus.py
import json
import sys
from collections import Counter
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from rag.contracts.metadata import (
    NULLABLE_KEYS, CONTRACT_VERSION, Issue, is_missing, validate_record,
)


class Command(BaseCommand):
    help = '按 RAG metadata 契约校验语料 JSONL（只读；V1..V13；含 BC-1 静默条款）'

    def add_arguments(self, parser):
        parser.add_argument('--file', type=str, default=None, help='指定 JSONL（默认取 rag_corpus/ 最新 admission_corpus_*.jsonl）')
        parser.add_argument('--limit', type=int, default=None, help='只校验前 N 行')
        parser.add_argument('--strict', action='store_true', help='warning 也计为失败（退出码 1）')

    def _default_file(self):
        import re
        base = Path(settings.BASE_DIR) / 'rag_corpus'
        # 默认仅取"纯日期全量文件"（admission_corpus_YYYYMMDD.jsonl），按日期取最新；
        # 增量文件（*_since<N>）不作为默认目标，字典序会误选
        full = [f for f in base.glob('admission_corpus_*.jsonl')
                if re.fullmatch(r'admission_corpus_\d{8}\.jsonl', f.name)]
        if full:
            return sorted(full)[-1]
        cands = sorted(base.glob('admission_corpus_*.jsonl'))
        if not cands:
            self.stderr.write('未找到 rag_corpus/admission_corpus_*.jsonl，请用 --file 指定')
            raise SystemExit(2)
        return cands[-1]

    def handle(self, *args, **opts):
        path = Path(opts['file']) if opts['file'] else self._default_file()
        limit = opts['limit']

        records = bad_lines = json_fail = 0
        err = warn = 0
        rule_level = Counter()          # (rule, level) -> count
        nullable_miss = Counter()       # key -> missing count
        bc1_hits = 0                    # VE 位次缺失（静默命中，佐证 V12）
        seen_ids = set()
        dup_ids = 0
        samples = []                    # 前 10 条违规明细
        line_no = 0

        with open(path, encoding='utf-8') as f:
            for raw_line in f:
                if limit is not None and records >= limit:
                    break
                line_no += 1
                raw_line = raw_line.strip()
                if not raw_line:
                    continue
                try:
                    obj = json.loads(raw_line)
                except Exception as e:
                    json_fail += 1
                    bad_lines += 1
                    err += 1
                    rule_level[('V1', 'error')] += 1
                    if len(samples) < 10:
                        samples.append(f'L{line_no} V1 error: JSON 解析失败 {e}')
                    continue
                records += 1

                issues = validate_record(obj, line_no=line_no)

                # V6 全库唯一性（跨行）
                mid = obj.get('metadata', {}).get('admission_data_id') if isinstance(obj.get('metadata'), dict) else None
                if isinstance(mid, int) and not isinstance(mid, bool):
                    if mid in seen_ids:
                        dup_ids += 1
                        issues.append(Issue('V6', 'error', 'admission_data_id',
                                            'id 重复（全库唯一性违反）', line_no))
                    else:
                        seen_ids.add(mid)

                # BC-1 命中计数（不产生 Issue）
                meta = obj.get('metadata') if isinstance(obj.get('metadata'), dict) else {}
                if meta.get('exam_type') == 'VE':
                    if is_missing(meta.get('admission_rank')) and is_missing(meta.get('admission_rank_num')):
                        bc1_hits += 1

                # 可空键缺失率
                for k in NULLABLE_KEYS:
                    if k in meta and is_missing(meta[k]):
                        nullable_miss[k] += 1

                if issues:
                    bad_lines += 1
                    for it in issues:
                        rule_level[(it.rule, it.level)] += 1
                        if it.level == 'error':
                            err += 1
                        else:
                            warn += 1
                        if len(samples) < 10:
                            samples.append(f'L{it.line_no} {it.rule} {it.level} [{it.key}] {it.message}')

        o = self.stdout.write
        o('====== validate_rag_corpus ======')
        o(f'契约版本: {CONTRACT_VERSION}')
        o(f'语料文件: {path}')
        o(f'记录数: {records} | 违规行数: {bad_lines} | error: {err} | warning: {warn} | JSON不可解析: {json_fail}')
        o(f'BC-1 静默命中（VE 位次缺失，按契约不报告）: {bc1_hits}')
        o(f'id 重复（V6 跨行）: {dup_ids}')
        o('--- 按规则分组 ---')
        if rule_level:
            for (r, lv), c in sorted(rule_level.items()):
                o(f'  {r} [{lv}]: {c}')
        else:
            o('  （无违规）')
        o('--- 可空键缺失率（按出现次数降序）---')
        for k, c in nullable_miss.most_common():
            o(f'  {k}: {c} ({100.0*c/records:.1f}%)' if records else f'  {k}: {c}')
        if samples:
            o('--- 前 10 条违规明细 ---')
            for s in samples:
                o(f'  {s}')

        exit_code = 1 if (err > 0 or (opts['strict'] and warn > 0)) else 0
        o(f'退出码: {exit_code}')
        raise SystemExit(exit_code)
