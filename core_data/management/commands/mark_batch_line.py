# -*- coding: utf-8 -*-
"""M4-3-OC-8：一分一段表「批次线标记」命令（词 §2.3）。

批次线分数【不落 settings、不落常量】（Lzy 2026-10-24 v2 裁决）：它由省考试院公布，
唯一存放处＝ ScoreRankTable 上被标记的那一行（分数＝该行 score，位次＝该行 cumulative，
与该年一分一段表同源同表 ⇒ 不存在「配置与表不一致」的可能）。

纪律（词 §2.3 五条，逐条实现）：
1. 🔴 只在【既有行】上打标记：按 (province, exam_type, candidate_type, admission_year, score) 查行，
   查不到 ⇒ 该分数项报错并以非零码退出——绝不插行、绝不就近取分（不编造纪律）。
2. 同组同类型唯一：置标记前先清除该组同类旧标记（排除本次行），防止一年出现两条 'BK'（清除＝重置为本批次线之外的默认值 NB）。
3. --dry-run 只打印将要标记的行（分数 / cumulative / 原 batch_line 值），不写库。
4. 逐项打印 score → cumulative，供 PM 核对真值（词 §2.4 表）。
5. 不改 import_score_rank：其 update_or_create 的 defaults 不含 batch_line ⇒ 重导表不抹标记。
"""
from django.core.management.base import BaseCommand, CommandError

from core_data.models import ScoreRankTable
from common.province import PROVINCE_CODES

PROVINCE_DEFAULT = ScoreRankTable.PROVINCE_DEFAULT
EXAM_TYPE_DEFAULT = 'GK'          # BC-1：VE 官方不提供一分一段表
KINDS = (('BK', '本科批控制线'), ('ZK', '专科批控制线'))
ARG_NAME = {'BK': 'benke', 'ZK': 'zhuanke'}   # KINDS 的批次线类型 → 命令行参数 dest


class Command(BaseCommand):
    help = '标记某年某考生类别的本科批/专科批控制线所在行（M4-3-OC-8，只改既有行，绝不新增行）'

    def add_arguments(self, parser):
        parser.add_argument('--year', type=int, required=True, help='一分一段表年份（admission_year）')
        parser.add_argument('--candidate-type', type=str, required=True, help='考生类别（WL／LS）')
        parser.add_argument('--benke', type=int, default=None, help='本科批控制线分数')
        parser.add_argument('--zhuanke', type=int, default=None, help='专科批控制线分数')
        parser.add_argument('--province', type=str, choices=PROVINCE_CODES, default=PROVINCE_DEFAULT, help='省份（两位缩略名，默认 FJ）')
        parser.add_argument('--exam-type', type=str, default=EXAM_TYPE_DEFAULT, help='考试类型（默认 GK）')
        parser.add_argument('--dry-run', action='store_true', help='只打印将要标记的行，不写库')

    def handle(self, *args, **opts):
        targets = [(kind, label, opts.get(ARG_NAME[kind])) for kind, label in KINDS
                   if opts.get(ARG_NAME[kind]) is not None]
        if not targets:
            raise CommandError('至少需要 --benke 或 --zhuanke 之一，否则本次无任何事可做')

        base = dict(province=opts['province'], exam_type=opts['exam_type'],
                    candidate_type=opts['candidate_type'], admission_year=opts['year'])
        w = self.stdout.write
        w('====== mark_batch_line ======')
        w('定位键: %(province)s / %(exam_type)s / %(candidate_type)s / %(admission_year)s' % base)
        w('模式: %s' % ('DRY-RUN（未写库）' if opts['dry_run'] else '实写'))

        # ① 先全部校验：任一项查不到 ⇒ 整批不写（避免半套标记）
        resolved, missing = [], []
        for kind, label, score in targets:
            row = ScoreRankTable.objects.filter(score=score, **base).first()
            if row is None:
                missing.append('%s=%s' % (kind, score))
                continue
            resolved.append((kind, label, row))
        if missing:
            raise CommandError(
                '一分一段表查不到以下批次线行：%s（%s）⇒ 拒绝写入：绝不插行、绝不就近取分（词 §2.3-1）'
                % (', '.join(missing), base['candidate_type']))

        # ② 打标记（同类旧标记先清除，保证同组同类型唯一）
        for kind, label, row in resolved:
            old = row.batch_line
            cleared = 0
            if not opts['dry_run']:
                cleared = (ScoreRankTable.objects.filter(**base, batch_line=kind)
                           .exclude(pk=row.pk).update(batch_line=ScoreRankTable.BATCH_LINE_NONE))
                row.batch_line = kind
                row.save(update_fields=['batch_line'])
            w('  %-8s %-10s score=%-4s -> cumulative=%-8s 原标记=%r 清除旧同类标记=%d 行 pk=%s'
              % (kind, label, row.score, row.cumulative, old, cleared, row.pk))

        w('本次%s项: %d' % ('将标记' if opts['dry_run'] else '已标记', len(resolved)))
        if not opts['dry_run']:
            w('全库计数: NB=%d BK=%d ZK=%d 表总行数=%d（标记不新增行）'
              % (ScoreRankTable.objects.filter(batch_line=ScoreRankTable.BATCH_LINE_NONE).count(),
                 ScoreRankTable.objects.filter(batch_line='BK').count(),
                 ScoreRankTable.objects.filter(batch_line='ZK').count(),
                 ScoreRankTable.objects.count()))