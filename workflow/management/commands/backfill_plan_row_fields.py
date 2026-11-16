# -*- coding: utf-8 -*-
"""存量方案行补齐 9 键：办学层次 / 办学性质 / 所在地区 / 所在城市 / 专业方向 /
面向(定向)地区 / 考生类别显示 / 专业大类 / 三年走势。

背景：工作台「志愿行详情」抽屉读的是行内这 9 个键，但历史落库白名单只有 17 键，
      这些键从未写进 `Plan.content['optimal_plan']`（前端白名单已补齐，存量行靠本命令回查填回，
      否则只能整份重新生成方案）。

口径（与生成器同源，禁在本命令另写一套）：
  - 办学性质标签：`HungarianPlanGenerator._get_school_nature_label`
  - 三年走势：`HungarianPlanGenerator._load_year_map` ＋ 5 键裁剪
    （键与 `BE-W21-26` 落库结构逐字段一致：admission_year / lowest_score /
      admission_rank / planned_enrollment / tuition_fee）
  - 其余键：与 `PlanGenerator._generate_result` 完全相同的取法

纪律：
  🔴 只补缺失（键不存在，或值为 None / '' / []），**已有非空值一律不动**（禁覆盖用户改过的值）
  🔴 解析不出 ⇒ 记 unresolved 跳过，**禁编造**；行内校名与库内校名不一致 ⇒ 同样跳过（防张冠李戴）
  🔴 只改 `content['optimal_plan']` 内的行，其它键一律不碰；行数与行序不变
  🔴 写库用 `.update()` 绕过 `auto_now`，保住 `updated_at` 语义
  🔴 默认 dry-run；`--execute` 前必须先成功落盘备份；`--rollback <备份文件>` 可整体还原
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q

from ai_analysis.services import HungarianPlanGenerator
from core_data.models import AdmissionData, AdmissionMajorCode
from core_data.services.ref_data import row_combo
from workflow.models import Plan, Student

FIELDS = (
    'education_level', 'school_nature', 'province', 'city',
    'major_direction', 'target_region', 'candidate_type_display',
    'major_category', 'history',
)


def _empty(v):
    return v is None or v == '' or v == [] or v == {}


def _pos_int(v):
    s = str(v).strip() if v is not None else ''
    if not s.isdigit():
        return None
    n = int(s)
    return n if n > 0 else None


def _s(v):
    s = str(v).strip() if v is not None else ''
    return s or None


def _am_qs():
    return AdmissionMajorCode.objects.select_related(
        'admission_code', 'admission_code__university', 'major')


def _find_am_by_combo(combo, year):
    """按 row_combo 在指定年份定位招生专业行（同 combo 同年多行取 id 最小）。"""
    if not combo or combo[0] is None or combo[1] is None:
        return None
    cond = Q(admission_code__admission_year=year,
             admission_code__university_id=combo[0],
             major_id=combo[1],
             candidate_type=combo[2])
    # 🔴 major_direction / target_region 实库为 NULL 三态，空键须同时匹配 NULL 与空串
    for f, v in (('major_direction', combo[3]), ('target_region', combo[4])):
        if v:
            cond &= Q(**{f: v})
        else:
            cond &= (Q(**{f: ''}) | Q(**{f + '__isnull': True}))
    return _am_qs().filter(cond).order_by('id').first()


def _resolve(row, year):
    """返回 (am, how)；解析不出返回 (None, reason)。"""
    amid = row.get('admission_major_id')
    if isinstance(amid, int) and amid > 0:
        am = _am_qs().filter(pk=amid).first()
        if am is not None:
            if am.admission_code.admission_year == year:
                return am, 'major_id'
            alt = _find_am_by_combo(row_combo(am), year)
            return (alt, 'major_id+combo') if alt is not None else (None, 'combo_miss')

    adid = row.get('admission_data_id')
    if isinstance(adid, int) and adid > 0:
        ad = (AdmissionData.objects.filter(pk=adid)
              .select_related('admission_major__admission_code',
                              'admission_major__major')
              .first())
        if ad is not None:
            am_old = ad.admission_major
            if am_old.admission_code.admission_year == year:
                return _am_qs().filter(pk=am_old.pk).first(), 'data_id'
            alt = _find_am_by_combo(row_combo(am_old), year)
            return (alt, 'data_id+combo') if alt is not None else (None, 'combo_miss')

    pc, mc = _s(row.get('project_code')), _s(row.get('major_code'))
    if pc and mc:
        qs = _am_qs().filter(admission_code__admission_year=year,
                             admission_code__project_code=pc, major_code=mc)
        ct = _s(row.get('candidate_type'))
        if ct:
            qs = qs.filter(candidate_type=ct)
        am = qs.order_by('id').first()
        return (am, 'codes') if am is not None else (None, 'codes_miss')

    return None, 'no_link'


def _build_values(am, year_map, gen):
    """一行应补的 9 个值（取法与生成器一致）。"""
    ac = am.admission_code
    uni = ac.university
    y = int(ac.admission_year)
    combo = row_combo(am)
    hist = []
    for hy in (y, y - 1, y - 2):
        d = year_map.get((combo, hy))
        if d is None:
            continue
        hist.append({
            'admission_year': hy,
            'lowest_score': d.lowest_score,
            'admission_rank': d.admission_rank,
            'planned_enrollment': d.planned_enrollment,
            'tuition_fee': d.tuition_fee,
        })
    return {
        'education_level': str(uni.education_level) if uni and uni.education_level else None,
        'school_nature': gen._get_school_nature_label(uni.school_nature) if uni else None,
        'province': str(uni.region) if uni and uni.region else None,
        'city': str(uni.city) if uni and uni.city else None,
        'major_direction': str(am.major_direction) if am.major_direction else None,
        'target_region': str(am.target_region) if am.target_region else None,
        'candidate_type_display': str(am.get_candidate_type_display()),
        'major_category': str(am.major.major_category) if am.major else None,
        'history': hist,
    }


def _plan_year(plan, student):
    year = _pos_int(getattr(student, 'admission_year', None)) if student else None
    if year is None:
        year = _pos_int((plan.content or {}).get('ref_basis', {}).get('data_year'))
    return year


def _plan_patch(plan, student, gen, year):
    """返回 (new_content, report)。只改 optimal_plan 内的行。"""
    content = json.loads(json.dumps(plan.content or {}))
    rows = content.get('optimal_plan') or []
    rep = {'rows': len(rows), 'resolved': 0, 'fill': Counter(), 'touched': 0,
           'unresolved': [], 'mismatch': []}
    if not rows:
        return content, rep

    pairs, ams = [], []
    for idx, r in enumerate(rows):
        if not isinstance(r, dict):
            rep['unresolved'].append((idx, 'not_dict'))
            continue
        am, how = _resolve(r, year)
        if am is None:
            rep['unresolved'].append((idx, how))
            continue
        want = _s(r.get('university_name'))
        got = _s(am.admission_code.university.name) if am.admission_code.university else None
        if want and got and want != got:
            rep['mismatch'].append((idx, want, got))
            continue
        pairs.append((idx, r, am))
        ams.append(am)

    year_map = gen._load_year_map(ams, year) if ams else {}

    for idx, r, am in pairs:
        rep['resolved'] += 1
        vals = _build_values(am, year_map, gen)
        added = {}
        for k in FIELDS:
            if _empty(r.get(k)) and not _empty(vals[k]):
                added[k] = vals[k]
        if not added:
            continue
        rows[idx].update(added)
        rep['touched'] += 1
        for k in added:
            rep['fill'][k] += 1

    content['optimal_plan'] = rows
    return content, rep


class Command(BaseCommand):
    help = '存量方案行补齐 9 键（默认 dry-run，不写库）'

    def add_arguments(self, parser):
        parser.add_argument('--execute', action='store_true', help='真正写库（默认只 dry-run）')
        parser.add_argument('--only', default='', help='只处理指定 plan id，逗号分隔')
        parser.add_argument('--backup', default='', help='备份文件路径（--execute 时默认写到 logs/）')
        parser.add_argument('--rollback', default='', help='从备份文件还原（配合 --execute 才真正写）')

    def handle(self, *args, **opts):
        only = [int(x) for x in opts['only'].split(',') if x.strip().isdigit()]
        plans = Plan.objects.all().order_by('id')
        if only:
            plans = plans.filter(id__in=only)

        if opts['rollback']:
            return self._rollback(plans, opts['rollback'], execute=opts['execute'])

        # 🔴 不实例化：`__init__` 会构建 GradientPredictor（模型依赖），回填只需纯读方法
        gen = HungarianPlanGenerator.__new__(HungarianPlanGenerator)

        self.stdout.write('%-4s %-5s %-8s %-5s %s' % ('plan', 'rows', 'resolved', '补行', '逐键(键:行数)'))
        self.stdout.write('-' * 92)

        prepared, total, detail = [], Counter(), []
        for p in plans:
            student = Student.objects.filter(pk=p.student_id).first()
            year = _plan_year(p, student)
            if year is None:
                self.stdout.write('P%-3d 无数据年，跳过' % p.id)
                continue
            new_c, rep = _plan_patch(p, student, gen, year)
            changed = rep['touched'] > 0
            self.stdout.write('%-4d %-5d %-8s %-5d %s' % (
                p.id, rep['rows'], '%d/%d' % (rep['resolved'], rep['rows']),
                rep['touched'],
                ' '.join('%s:%d' % (k, v) for k, v in sorted(rep['fill'].items())) or '-'))
            total['plans'] += 1
            total['rows'] += rep['rows']
            total['touched'] += rep['touched']
            for k, v in rep['fill'].items():
                total[k] += v
            if rep['unresolved'] or rep['mismatch']:
                detail.append((p.id, rep))
            if changed:
                prepared.append((p, new_c, rep))

        self.stdout.write('-' * 92)
        self.stdout.write('plans=%d rows=%d touched=%d 待写=%d' % (
            total['plans'], total['rows'], total['touched'], len(prepared)))
        if total:
            self.stdout.write('逐键合计：' + (' '.join(
                '%s:%d' % (k, total[k]) for k in FIELDS if total[k]) or '-'))

        for pid, rep in detail:
            if rep['unresolved']:
                self.stdout.write(self.style.WARNING(
                    'P%-3d 未解析 %d 行：%s' % (pid, len(rep['unresolved']), rep['unresolved'])))
            if rep['mismatch']:
                self.stdout.write(self.style.WARNING(
                    'P%-3d 校名不一致 %d 行：%s' % (pid, len(rep['mismatch']), rep['mismatch'][:5])))

        if not opts['execute']:
            self.stdout.write(self.style.WARNING('DRY-RUN：未写库。确认后加 --execute。'))
            return

        if not prepared:
            self.stdout.write(self.style.SUCCESS('无需写入（已全部补齐）'))
            return

        path = opts['backup'] or str(
            settings.BASE_DIR / 'logs' / ('backfill_plan_rows_%s.json'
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
            self.stdout.write('P%-3d rows %d->%d %s 补 %d 行' % (
                p.id, before_rows, after_rows, flag, rep['touched']))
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
