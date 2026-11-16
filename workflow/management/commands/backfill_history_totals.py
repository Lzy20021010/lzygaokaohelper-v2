# -*- coding: utf-8 -*-
"""存量方案「三年走势」补全省位次百分位分母（`total_candidates`）。

背景：工作台「志愿行详情」抽屉的走势条按「位次 ÷ 该年同类别考生总数」画百分位。
      该分母由 `BE-W21-28` 写进 history 每个点；存量方案的行是旧结构（无该键），
      靠本命令一次性回查补齐，不必重新生成方案。

口径（与生成器同源，禁在本命令另写一套）：
  - 分母：`core_data.services.ref_data.load_year_totals`
  - 考生类别：行内 `candidate_type` → 该行 `admission_major_id` 反查 → 考生自身 `candidate_type`
  - 考试类型 / 省份：考生 `exam_type` / `exam_province`

纪律：
  🔴 只补缺失（键不存在或值为 None）；已有非空值一律不动，与目标值不一致记 conflict 并跳过
  🔴 取不到分母（高职分类考试无一分一段表、类别不明）⇒ 跳过，**禁编造**
  🔴 只改 history 内 `total_candidates` 一个键，其它键、行序、行数一概不碰
  🔴 写库用 `.update()` 绕过 `auto_now`，保住 `updated_at` 语义
  🔴 默认 dry-run；`--execute` 前必须先成功落盘备份；`--rollback <备份文件>` 可整体还原
"""
from __future__ import annotations

import json
from datetime import datetime

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core_data.models import AdmissionMajorCode
from core_data.services.ref_data import load_year_totals
from common.province import province_label
from workflow.models import Plan


def _year(v):
    try:
        y = int(str(v).strip())
    except (TypeError, ValueError):
        return None
    return y if 2000 <= y <= 2100 else None


class Command(BaseCommand):
    help = '存量方案历史走势补全省位次百分位分母（total_candidates）'

    def add_arguments(self, parser):
        parser.add_argument('--execute', action='store_true',
                            help='真正写库（缺省 dry-run）')
        parser.add_argument('--plan-id', type=int, action='append', default=None,
                            help='只处理指定方案 id，可重复')
        parser.add_argument('--backup', default=None, help='备份文件路径（缺省 logs/…）')
        parser.add_argument('--rollback', default=None, help='按备份文件整体还原')

    def handle(self, *args, **opts):
        plans = Plan.objects.select_related('student').order_by('id')
        if opts['plan_id']:
            plans = plans.filter(pk__in=opts['plan_id'])
        if opts['rollback']:
            self._rollback(plans, opts['rollback'], opts['execute'])
            return

        # 分母查询缓存：(考试类型, 类别, 省份, 年份元组) → {(类别, 年): 总数}
        tcache = {}
        ct_cache = {}

        def totals_of(et, ct, years, prov):
            key = (et, ct, prov, tuple(sorted(years)))
            if key not in tcache:
                tcache[key] = load_year_totals(et, [ct], years, prov)
            return tcache[key]

        def row_ct(row):
            amid = row.get('admission_major_id')
            if isinstance(amid, int) and amid > 0:
                if amid not in ct_cache:
                    ct_cache[amid] = (
                        AdmissionMajorCode.objects.filter(pk=amid)
                        .values_list('candidate_type', flat=True).first() or '').strip()
                return ct_cache[amid]
            return ''

        total = {'plans': 0, 'rows': 0, 'points': 0, 'written': 0,
                 'already': 0, 'no_total': 0, 'conflict': 0, 'no_ct': 0}
        prepared = []
        detail = []

        for p in plans:
            content = p.content or {}
            rows = content.get('optimal_plan') or []
            student = p.student
            exam_type = (getattr(student, 'exam_type', '') or '').strip()
            # 考生省份存 FJ/JS，而 ScoreRankTable.province 存中文 ⇒ 查表前单点转换
            province = province_label(getattr(student, 'exam_province', '')) or None
            stu_ct = (getattr(student, 'candidate_type', '') or '').strip()

            rep = {'rows': len(rows), 'points': 0, 'written': 0,
                   'already': 0, 'no_total': 0, 'conflict': 0, 'no_ct': 0}
            new_rows = []
            changed = False

            for row in rows:
                row = dict(row)
                hist = row.get('history') or []
                rep['points'] += len(hist)
                if not hist:
                    new_rows.append(row)
                    continue
                ct = (row.get('candidate_type') or '').strip() or row_ct(row) or stu_ct
                if not ct:
                    rep['no_ct'] += len(hist)
                    new_rows.append(row)
                    continue
                years = {y for y in (_year(x.get('admission_year')) for x in hist) if y}
                tot = totals_of(exam_type, ct, years, province)
                new_hist = []
                for pt in hist:
                    pt = dict(pt)
                    y = _year(pt.get('admission_year'))
                    target = tot.get((ct, y))
                    if target is None:
                        rep['no_total'] += 1
                    elif pt.get('total_candidates') is not None:
                        if int(pt['total_candidates']) != int(target):
                            rep['conflict'] += 1
                        else:
                            rep['already'] += 1
                    else:
                        pt['total_candidates'] = int(target)
                        rep['written'] += 1
                        changed = True
                    new_hist.append(pt)
                row['history'] = new_hist
                new_rows.append(row)

            total['plans'] += 1
            total['rows'] += len(rows)
            for k in ('points', 'written', 'already', 'no_total', 'conflict', 'no_ct'):
                total[k] += rep[k]
            detail.append((p.id, rep))
            if changed:
                new_content = dict(content)
                new_content['optimal_plan'] = new_rows
                prepared.append((p, new_content, rep))

        self.stdout.write('-' * 92)
        for pid, rep in detail:
            self.stdout.write('P%-3d rows=%d points=%d 写入=%d 已一致=%d 无分母=%d 冲突=%d 无类别=%d' % (
                pid, rep['rows'], rep['points'], rep['written'], rep['already'],
                rep['no_total'], rep['conflict'], rep['no_ct']))
        self.stdout.write('-' * 92)
        self.stdout.write('plans=%d rows=%d points=%d 待写=%d 已一致=%d 无分母=%d 冲突=%d 无类别=%d' % (
            total['plans'], total['rows'], total['points'], total['written'],
            total['already'], total['no_total'], total['conflict'], total['no_ct']))
        self.stdout.write('分母查询次数=%d' % len(tcache))

        if not opts['execute']:
            self.stdout.write(self.style.WARNING('DRY-RUN：未写库。确认后加 --execute。'))
            return

        if not prepared:
            self.stdout.write(self.style.SUCCESS('无需写入（已全部补齐）'))
            return

        path = opts['backup'] or str(
            settings.BASE_DIR / 'logs' / ('backfill_history_totals_%s.json'
                                          % datetime.now().strftime('%Y%m%d_%H%M%S')))
        snapshot = {str(p.id): (p.content or {}) for p, _c, _r in prepared}
        try:
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(snapshot, f, ensure_ascii=False)
        except OSError as e:
            raise CommandError('备份写入失败，已中止：%s' % e)
        self.stdout.write('备份：%s（%d 份）' % (path, len(snapshot)))

        done = 0
        for p, new_c, rep in prepared:
            before_rows = len((p.content or {}).get('optimal_plan') or [])
            Plan.objects.filter(pk=p.id).update(content=new_c)
            p.refresh_from_db()
            after_rows = len((p.content or {}).get('optimal_plan') or [])
            flag = 'OK' if after_rows == before_rows else 'ROWS_CHANGED'
            self.stdout.write('P%-3d rows %d->%d %s 补 %d 点' % (
                p.id, before_rows, after_rows, flag, rep['written']))
            done += 1
        self.stdout.write(self.style.SUCCESS('EXECUTED %d plans' % done))

    def _rollback(self, plans, path, execute):
        try:
            with open(path, encoding='utf-8') as f:
                snapshot = json.load(f)
        except (OSError, ValueError) as e:
            raise CommandError('备份读取失败：%s' % e)
        hit = 0
        for p in plans:
            legacy = snapshot.get(str(p.id))
            if legacy is None:
                continue
            if not execute:
                self.stdout.write('P%-3d 可还原（rows=%d）' % (
                    p.id, len(legacy.get('optimal_plan') or [])))
                hit += 1
                continue
            Plan.objects.filter(pk=p.id).update(content=legacy)
            self.stdout.write('P%-3d 已还原' % p.id)
            hit += 1
        self.stdout.write(('ROLLBACK-EXECUTED %d' if execute else 'ROLLBACK-DRY %d') % hit)
