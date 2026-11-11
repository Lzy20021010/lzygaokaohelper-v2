# -*- coding: utf-8 -*-
"""BE-W17-5：dim_pref.school_level 数组化的存量迁移。

裁定（Lzy 2026-11-11 23:0x）：办学层次与报考批次脱钩，school_level 由 string 改 string[]。

用法：
    python manage.py migrate_dim_pref_school_level --dry-run   # 只打印，绝不写库
    python manage.py migrate_dim_pref_school_level --apply     # 先 dump 备份，再逐条改

迁移规则（逐档）：
  school_level
      'JC' / 'UG'    ⇒ ['JC'] / ['UG']
      None / 缺失     ⇒ []（形态统一）
      已是数组        ⇒ 过滤闭集、去重、保原序
  无 dim_pref 的档案 ⇒ 跳过
  任一键无需变更 ⇒ 该档跳过（幂等，重跑输出 0 变更）

🔴 只改 preferences（JSONField），不动表结构、不动 raw_demand、不动 major/region。
"""
import json
import os
from datetime import datetime

from django.conf import settings
from django.core.management.base import BaseCommand

from workflow.models import StudentProfile

LEVEL_SET = {'UG', 'JC'}


def _level_list(raw):
    """school_level 归一为数组：list 过滤闭集去重保序；str 包一层；其它给 []"""
    if isinstance(raw, (list, tuple)):
        out = []
        for x in raw:
            if isinstance(x, str) and x in LEVEL_SET and x not in out:
                out.append(x)
        return out
    if isinstance(raw, str):
        return [raw] if raw in LEVEL_SET else []
    return []


def migrate_one(pref):
    """返回 (new_pref, report)；report 为 None 表示该档无需改动"""
    dim = dict(pref.get('dim_pref') or {})
    old = dim.get('school_level')
    new = _level_list(old)
    if new == old and isinstance(old, list):
        return pref, None
    dim['school_level'] = new
    new_pref = dict(pref)
    new_pref['dim_pref'] = dim
    return new_pref, {'from': old, 'to': new}


class Command(BaseCommand):
    help = 'dim_pref.school_level 数组化存量迁移（BE-W17-5）'

    def add_arguments(self, parser):
        g = parser.add_mutually_exclusive_group(required=True)
        g.add_argument('--dry-run', action='store_true', help='只打印变更，绝不写库')
        g.add_argument('--apply', action='store_true', help='先 dump 备份，再写库')
        parser.add_argument('--student-id', type=int, default=None,
                            help='只处理指定考生（调试用）')

    def handle(self, *args, **opts):
        qs = StudentProfile.objects.all().order_by('id')
        if opts['student_id']:
            qs = qs.filter(student_id=opts['student_id'])

        rows, skipped = [], 0
        for p in qs:
            pref = p.preferences or {}
            if not isinstance(pref.get('dim_pref'), dict):
                skipped += 1
                continue
            new_pref, rep = migrate_one(pref)
            if rep is None:
                skipped += 1
                continue
            rows.append((p, new_pref, rep))

        self.stdout.write('扫描 %d 条｜待改 %d 条｜跳过 %d 条（无 dim_pref / 无需变更）'
                          % (qs.count(), len(rows), skipped))
        for p, _, rep in rows:
            self.stdout.write('--- P%d / student=%s ---' % (p.id, p.student_id))
            self.stdout.write('  school_level from    : %r' % (rep['from'],))
            self.stdout.write('  school_level to      : %r' % (rep['to'],))

        if opts['dry_run']:
            self.stdout.write(self.style.WARNING('dry-run：未写库。'))
            return
        if not rows:
            self.stdout.write(self.style.SUCCESS('无需要迁移的档案，0 变更。'))
            return

        stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        backup_dir = os.path.join(str(settings.BASE_DIR), 'logs', 'backup')
        os.makedirs(backup_dir, exist_ok=True)
        backup_path = os.path.join(backup_dir, 'preferences_before_dim_pref_school_level_%s.json' % stamp)
        with open(backup_path, 'w', encoding='utf-8') as f:
            json.dump({str(p.id): (p.preferences or {}) for p, _, _ in rows},
                      f, ensure_ascii=False, indent=2, default=str)
        self.stdout.write('备份已写：%s' % backup_path)

        for p, new_pref, _ in rows:
            p.preferences = new_pref
            p.save(update_fields=['preferences'])

        self.stdout.write(self.style.SUCCESS('已迁移 %d 条。' % len(rows)))
