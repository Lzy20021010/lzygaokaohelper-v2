# -*- coding: utf-8 -*-
"""B 方案 BE-3：把存量 Plan.content['optimal_plan'] 统一到 schema v2。

四类历史形态（判别见 §二）：
  A  旧 PlanGenerator：admission_code(4位) + 7位拼接 major_code
  B  agent：只有 admission_major_id
  C  工作台：project_code + 短 major_code + prev_*（已基本合规）
  D  10-15 遗留：只有 admission_data_id

🔴 取数年份总则（B 方案规格 §1.5）：
   plan_y            = {Y}   当年计划（填报时已公布）
   plan_prev/prev_*  = {Y-1} 前一年录取结果
   ref_rank 锚点     = {Y-1} 前一年投档位次
   ref_score 分段表  = {Y}
   ref_basis.data_year = Student.admission_year（**禁硬编码**）

🔴 不压 PlanSnapshot（迁移不走 perform_update），回滚只能靠 content_legacy。
🔴 不改 updated_at（用 .update(content=...) 绕过 auto_now）。
"""
from __future__ import annotations

import copy
import hashlib
import json
from collections import Counter

from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core_data.models import AdmissionData, AdmissionMajorCode
from core_data.services.ref_data import (
    calc_ref_rank, calc_ref_score, fmt_num, load_year_data, row_combo)
from workflow.models import Plan, Student

SCHEMA_VERSION = 2
TARGET_KEYS = ('project_code', 'project_name', 'university_name', 'province', 'city',
               'candidate_type', 'major_code', 'major_name', 'major_direction',
               'plan_y', 'plan_prev', 'prev_highest', 'prev_lowest', 'prev_average',
               'prev_rank', 'ref_rank', 'ref_score')
# 迁移后必须消失的旧键
DROP_KEYS = ('admission_code', 'planned_enrollment', 'reference_rank', 'tuition_fee')


# ----------------------------------------------------------------- 小工具

def _pos_int(v):
    s = str(v).strip() if v is not None else ''
    if not s.isdigit():
        return None
    n = int(s)
    return n if n > 0 else None


def _s(v):
    """非空转 str，空转 None（禁空串）。"""
    s = str(v).strip() if v is not None else ''
    return s or None


def _md5(obj):
    return hashlib.md5(
        json.dumps(obj, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


def _norm(v):
    """比较用归一：None 与 '' 视为同一空值，其余转 str 去首尾空白。"""
    return '' if v is None else str(v).strip()


def classify_row(row):
    if not isinstance(row, dict):
        return 'X'
    if 'admission_code' in row:
        return 'A'
    if 'project_code' in row:
        return 'C'
    if 'admission_major_id' in row:
        return 'B'
    if 'admission_data_id' in row:
        return 'D'
    return 'X'


def classify_plan(rows):
    for r in rows:
        c = classify_row(r)
        if c != 'X':
            return c
    return 'X' if rows else 'EMPTY'


def find_am_by_combo(combo, year):
    """按 combo + 年份取 AdmissionMajorCode（同 combo 同年多行取 id 最小）。"""
    if combo is None or combo[0] is None or combo[1] is None:
        return None
    cond = Q(admission_code__admission_year=year,
             admission_code__university_id=combo[0],
             major_id=combo[1],
             candidate_type=combo[2])
    # 🔴 major_direction / target_region 实库为 NULL 三态，空键须同时匹配 NULL 与空串
    for _f, _v in (('major_direction', combo[3]), ('target_region', combo[4])):
        if _v:
            cond &= Q(**{_f: _v})
        else:
            cond &= (Q(**{_f: ''}) | Q(**{_f + '__isnull': True}))
    return (AdmissionMajorCode.objects
            .filter(cond)
            .select_related('admission_code', 'admission_code__university', 'major')
            .order_by('id')
            .first())


def resolve_am(row, cls, year):
    """把一行解析成「{Y} 年的 AdmissionMajorCode」。解析不出返回 None。"""
    if cls == 'A':
        code = _s(row.get('admission_code'))
        mc = _s(row.get('major_code'))
        if not code or not mc:
            return None
        short = mc[len(code):] if mc.startswith(code) else (mc[-3:] if len(mc) > 3 else mc)
        qs = AdmissionMajorCode.objects.filter(
            admission_code__admission_year=year,
            admission_code__project_code=code,
            major_code=short)
        # 🔴 同一 project_code 下 WL/LS 共用同一套 major_code 序号，
        #    不加科类过滤会被 id 更小的另一组抢走 ⇒ 专业张冠李戴（P1 实测 37 行）
        ct = _s(row.get('candidate_type'))
        if ct:
            qs = qs.filter(candidate_type=ct)
        return (qs.select_related('admission_code', 'admission_code__university', 'major')
                .order_by('id')
                .first())

    if cls == 'B':
        am = (AdmissionMajorCode.objects
              .filter(id=row.get('admission_major_id'))
              .select_related('admission_code', 'admission_code__university', 'major')
              .first())
        if am is None:
            return None
        if am.admission_code.admission_year == year:
            return am
        return find_am_by_combo(row_combo(am), year)

    if cls == 'D':
        ad = (AdmissionData.objects
              .filter(id=row.get('admission_data_id'))
              .select_related('admission_major__admission_code',
                              'admission_major__admission_code__university',
                              'admission_major__major')
              .first())
        if ad is None:
            return None
        am_old = ad.admission_major
        if am_old.admission_code.admission_year == year:
            return AdmissionMajorCode.objects.select_related(
                'admission_code', 'admission_code__university', 'major').get(pk=am_old.pk)
        return find_am_by_combo(row_combo(am_old), year)

    if cls == 'C':
        # 已合规，只补 ref_score / university_name，仍需 am 才能算
        pc = _s(row.get('project_code'))
        mc = _s(row.get('major_code'))
        if not pc or not mc:
            return None
        return (AdmissionMajorCode.objects
                .filter(admission_code__admission_year=year,
                        admission_code__project_code=pc,
                        major_code=mc)
                .select_related('admission_code', 'admission_code__university', 'major')
                .order_by('id')
                .first())

    return None


def build_row(row, cls, am, student, year):
    """产出一行 schema v2。返回 (new_row, missing_keys_list)。

    🔴 am 为 None ⇒ 原行保留 + `_unresolved` 标记，**禁删行**。
    """
    if am is None:
        out = dict(row)
        out['_unresolved'] = 'no_major_in_exam_year'
        return out, list(TARGET_KEYS)

    ac = am.admission_code
    uni = ac.university
    d_y = load_year_data(am, year)
    d_prev = load_year_data(am, year - 1)

    rank = _pos_int(getattr(student, 'rank', None)) if student else None
    etype = str(student.exam_type) if student else None
    ctype = str(am.candidate_type)

    ref_rank = calc_ref_rank((d_prev or {}).get('admission_rank'), rank, etype, ctype,
                            year, 'rank')
    ref_score = calc_ref_score(ref_rank, etype, ctype, year)
    if ref_score is None:
        ref_rank = None   # M5：ref_rank/ref_score 同生共死（分段表覆盖不到 ⇒ 成对落 null）

    out = dict(row)
    for k in DROP_KEYS:
        out.pop(k, None)

    out.update({
        'project_code': _s(ac.project_code),
        'project_name': _s(ac.project_name),
        'university_name': _s(uni.name) if uni else None,
        'province': _s(uni.region) if uni else None,
        'city': _s(uni.city) if uni else None,
        'candidate_type': ctype,
        'major_code': _s(am.major_code),
        'major_name': (_s(am.major.major_name) if am.major else None)
                      or _s(am.major_direction) or _s(out.get('major_name')),
        'major_direction': _s(am.major_direction) or _s(out.get('major_direction')),
        'plan_y': fmt_num((d_y or {}).get('planned_enrollment')),
        'plan_prev': fmt_num((d_prev or {}).get('planned_enrollment')),
        'prev_highest': fmt_num((d_prev or {}).get('highest_score')),
        'prev_lowest': fmt_num((d_prev or {}).get('lowest_score')),
        'prev_average': fmt_num((d_prev or {}).get('average_score')),
        'prev_rank': fmt_num((d_prev or {}).get('admission_rank')),
        'ref_rank': ref_rank,
        'ref_score': ref_score,
        'admission_major_id': int(am.id),
        'admission_data_id': (d_y or {}).get('ad_id'),
    })
    out.pop('_unresolved', None)

    # D 类 citation 含年份/专业名，必须重拼，否则出现「2025 数据 + 2024 引用串」
    if cls == 'D' and ('citation' in row or out.get('citation')):
        parts = [p for p in (out.get('university_name'), out.get('major_name')) if p]
        if parts:
            out['citation'] = ' · '.join(
                parts + ['%d年' % year]
                + ([str(am.get_candidate_type_display())] if hasattr(
                    am, 'get_candidate_type_display') else [])
                  + ([str(out.get('major_direction'))] if out.get('major_direction') else []))

    missing = [k for k in TARGET_KEYS if out.get(k) in (None, '')]
    return out, missing


def migrate_content(plan, student, force=False):
    """返回 (new_content, report_dict, changed_bool)。"""
    content = copy.deepcopy(plan.content or {})
    rows = content.get('optimal_plan') or []
    if not rows:
        return content, {'cls': 'EMPTY', 'rows': 0}, False

    cls = classify_plan(rows)
    year = _pos_int(getattr(student, 'admission_year', None)) if student else None
    if year is None:
        year = _pos_int((rows[0] or {}).get('admission_year')) or None

    basis_old = content.get('ref_basis') or {}
    if basis_old.get('schema_version') == SCHEMA_VERSION and not force:
        return content, {'cls': cls, 'rows': len(rows), 'skipped': True}, False

    new_rows, missing_all = [], Counter()
    changed_all, chg_cells = Counter(), 0
    hit_prev = 0
    for r in rows:
        rc = classify_row(r)
        am = resolve_am(r, rc, year) if year else None
        nr, miss = build_row(r, rc, am, student, year) if year else (dict(r), list(TARGET_KEYS))
        new_rows.append(nr)
        for k in miss:
            missing_all[k] += 1
        if isinstance(r, dict):
            for k in TARGET_KEYS:
                if _norm(r.get(k)) != _norm(nr.get(k)):
                    changed_all[k] += 1
                    chg_cells += 1
        if nr.get('prev_rank'):
            hit_prev += 1

    if 'content_legacy' not in content:
        content['content_legacy'] = json.loads(json.dumps(plan.content or {}))

    content['optimal_plan'] = new_rows
    content['ref_basis'] = {
        'schema_version': SCHEMA_VERSION,
        'student_rank': _pos_int(getattr(student, 'rank', None)) if student else None,
        'exam_type': str(student.exam_type) if student else None,
        'candidate_type': str(student.candidate_type) if student else None,
        'data_year': year,
        # C 类 ref_rank 是旧 k 算的，填现算 k 会让 BE-4 恒报漂移 ⇒ 记 None（BE-4 跳过该因子）
        'k_used': None,
        'calc_at': timezone.now().isoformat(),
        'source': 'migrate',
    }

    report = {
        'cls': cls,
        'rows': len(rows),
        'changed_keys': dict(changed_all),   # 键 → 发生变化的行数（真实统计，非常量）
        'chg_cells': chg_cells,
        'missing': dict(missing_all),
        'prev_hit': hit_prev,
        'year': year,
    }
    return content, report, True


class Command(BaseCommand):
    help = 'B 方案 BE-3：存量 Plan.content 统一到 schema v2（默认 dry-run，不写库）'

    def add_arguments(self, parser):
        parser.add_argument('--execute', action='store_true', help='真正写库（默认只 dry-run）')
        parser.add_argument('--rollback', action='store_true', help='content ← content_legacy')
        parser.add_argument('--only', default='', help='只处理指定 id，逗号分隔，如 45,44')
        parser.add_argument('--force', action='store_true', help='忽略幂等闸，强制重算')

    def handle(self, *args, **opts):
        only = [int(x) for x in opts['only'].split(',') if x.strip().isdigit()]
        plans = Plan.objects.all().order_by('id')
        if only:
            plans = plans.filter(id__in=only)

        if opts['rollback']:
            return self._rollback(plans, execute=opts['execute'])

        hdr = ('id', 'cls', 'rows', 'chg', 'cells', 'prev', 'year')
        self.stdout.write('%-5s %-6s %-5s %-5s %-6s %-9s %-6s' % hdr)
        self.stdout.write('-' * 48)

        total = dict(plans=0, rows=0, skipped=0, changed=0)
        detail = []
        for p in plans:
            st = Student.objects.filter(pk=p.student_id).first()
            new_c, rep, changed = migrate_content(p, st, force=opts['force'])
            miss = rep.get('missing') or {}
            chg = rep.get('changed_keys') or {}
            self.stdout.write('%-5d %-6s %-5d %-5d %-6d %-9s %-6s' % (
                p.id, rep.get('cls'), rep.get('rows', 0),
                len(chg), rep.get('chg_cells', 0),
                '%d/%d' % (rep.get('prev_hit', 0), rep.get('rows', 0)),
                rep.get('year'),
            ))
            if changed:
                detail.append((p.id, rep.get('cls'), miss, chg))
            total['plans'] += 1
            total['rows'] += rep.get('rows', 0)
            if rep.get('skipped'):
                total['skipped'] += 1
            if changed:
                total['changed'] += 1

        self.stdout.write('-' * 48)
        self.stdout.write('plans=%d rows=%d changed=%d skipped=%d' % (
            total['plans'], total['rows'], total['changed'], total['skipped']))

        if detail:
            self.stdout.write('')
            self.stdout.write('--- 明细（键:行数，不截断） ---')
            for pid, cls, miss, chg in detail:
                miss_s = ' '.join('%s:%d' % (k, v) for k, v in sorted(miss.items())) or '-'
                chg_s = ' '.join('%s:%d' % (k, v) for k, v in sorted(chg.items())) or '-'
                self.stdout.write('P%-4d %-4s miss %s' % (pid, cls, miss_s))
                self.stdout.write('       chg  %s' % chg_s)

        if not opts['execute']:
            self.stdout.write(self.style.WARNING(
                'DRY-RUN：未写库。确认后加 --execute 执行。'))
            return

        done = 0
        for p in plans:
            st = Student.objects.filter(pk=p.student_id).first()
            new_c, rep, changed = migrate_content(p, st, force=opts['force'])
            if not changed:
                continue
            before = _md5(p.content)
            with transaction.atomic():
                # 🔴 用 update() 绕过 auto_now，保住 updated_at 语义
                Plan.objects.filter(pk=p.id).update(content=new_c)
            p.refresh_from_db()
            after = _md5(p.content)
            # 🔴 备份保真：content_legacy 的 md5 必须等于迁移前 content 的 md5
            legacy_ok = _md5(p.content.get('content_legacy')) == before
            rows_ok = len(p.content.get('optimal_plan') or []) == rep.get('rows')
            self.stdout.write('P%-3d %s -> %s rows_ok=%s legacy=%s' % (
                p.id, before[:8], after[:8], rows_ok, 'Y' if legacy_ok else 'N'))
            done += 1
        self.stdout.write(self.style.SUCCESS('EXECUTED %d plans' % done))

    def _rollback(self, plans, execute):
        done = 0
        for p in plans:
            legacy = (p.content or {}).get('content_legacy')
            if not legacy:
                self.stdout.write('P%-3d no legacy, skip' % p.id)
                continue
            if not execute:
                self.stdout.write('P%-3d would restore (rows=%d)' % (
                    p.id, len(legacy.get('optimal_plan') or [])))
                done += 1
                continue
            with transaction.atomic():
                Plan.objects.filter(pk=p.id).update(content=legacy)
            done += 1
        self.stdout.write(('ROLLBACK-EXECUTED %d' if execute else 'ROLLBACK-DRY %d') % done)
