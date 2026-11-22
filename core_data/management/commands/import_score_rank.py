import csv

from django.core.management.base import BaseCommand, CommandError

from core_data.models import ScoreRankTable
from common.province import normalize_province

REQUIRED_HEADERS = {'province', 'exam_type', 'candidate_type', 'admission_year', 'score', 'count', 'cumulative'}


class Command(BaseCommand):
    help = '导入一分一段表 CSV（幂等 update_or_create；--dry-run 只校验不写库）'

    def add_arguments(self, parser):
        parser.add_argument('--file', type=str, required=True, help='CSV 路径（表头含 province,exam_type,candidate_type,admission_year,score,count,cumulative）')
        parser.add_argument('--dry-run', action='store_true', help='只校验与统计，不写库')
        parser.add_argument('--year', type=int, default=None, help='仅导入指定年份（可选）')

    def handle(self, *args, **opts):
        created = updated = skipped = 0
        valid_rows = 0
        skip_reasons = {}
        group_cum = {}          # (province, exam, ct, year) -> 已见最高分及其 cumulative（单调校验）
        groups = set()

        with open(opts['file'], encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f)
            if reader.fieldnames is None or not REQUIRED_HEADERS.issubset(set(reader.fieldnames)):
                raise CommandError(f'CSV 表头缺列，需要 {sorted(REQUIRED_HEADERS)}，实际 {reader.fieldnames}')

            for idx, row in enumerate(reader, start=2):
                province = normalize_province((row['province'] or '').strip())
                if province is None:
                    skip(f"L{idx}: 省份非法（须为两位缩略名 FJ／JS，实际 {(row['province'] or '').strip()!r}）")
                    continue
                exam_type = (row['exam_type'] or '').strip()
                candidate_type = (row['candidate_type'] or '').strip()
                year_raw = (row['admission_year'] or '').strip()
                score_raw = (row['score'] or '').strip()
                count_raw = (row['count'] or '').strip()
                cum_raw = (row['cumulative'] or '').strip()

                def skip(reason):
                    nonlocal skipped
                    skipped += 1
                    skip_reasons[reason] = skip_reasons.get(reason, 0) + 1

                if not (province and exam_type and candidate_type):
                    skip(f'L{idx}: 维度字段为空')
                    continue
                try:
                    year = int(year_raw)
                    score = int(score_raw)
                    cumulative = int(cum_raw)
                except ValueError:
                    skip(f'L{idx}: year/score/cumulative 非整数')
                    continue
                if score <= 0 or cumulative <= 0:
                    skip(f'L{idx}: score/cumulative 须为正整数')
                    continue
                if not count_raw:
                    skip(f'L{idx}: count 为空（本分数段人数必填）')
                    continue
                try:
                    count = int(count_raw)
                except ValueError:
                    skip(f'L{idx}: count 非整数')
                    continue
                if count < 0:
                    skip(f'L{idx}: count 须为非负整数')
                    continue
                if opts['year'] and year != opts['year']:
                    continue

                key = (province, exam_type, candidate_type, year)
                # 单调校验：分数降序遍历，cumulative 应单调不减（分越低累计越大）
                if key in group_cum:
                    prev_score, prev_cum = group_cum[key]
                    if score < prev_score and cumulative < prev_cum:
                        skip(f'L{idx}: cumulative 单调性违反（{key} score={score} cum={cumulative} 前行 cum={prev_cum}）')
                        continue
                # 记录该组当前最低分段（CSV 组内按分数降序，故最后行即为最小分数）
                if key not in group_cum or score < group_cum[key][0]:
                    group_cum[key] = (score, cumulative)
                groups.add(key)
                valid_rows += 1

                if opts['dry_run']:
                    continue

                _, is_new = ScoreRankTable.objects.update_or_create(
                    province=province, exam_type=exam_type, candidate_type=candidate_type,
                    admission_year=year, score=score,
                    defaults={'count': count, 'cumulative': cumulative},
                )
                if is_new:
                    created += 1
                else:
                    updated += 1

        w = self.stdout.write
        w('====== import_score_rank 完成 ======')
        w(f'模式: {"DRY-RUN（未写库）" if opts["dry_run"] else "实导"}')
        w(f'校验通过行数: {valid_rows}')
        if not opts['dry_run']:
            w(f'新增: {created} | 更新: {updated}')
        if skip_reasons:
            w('跳过原因分布:')
            for r, c in sorted(skip_reasons.items(), key=lambda x: -x[1])[:10]:
                w(f'  {r}: {c}')
        w('覆盖维度（exam_type × candidate_type × year）:')
        for g in sorted(groups):
            w(f'  {g[1]} × {g[2]} × {g[3]}（{g[0]}）')
        w(f'共 {len(groups)} 组')
