# -*- coding: utf-8 -*-
"""BE-W17-4：dim_pref 两项契约调整的存量迁移。

裁定（Lzy 2026-11-11）：
  21:47  special_req 裁掉 LF(学费低) / NH(离家近) —— 与 tuition_max / region_preference 语义重复
  21:48  career_goal 单值 → 字符串数组（可多选）

用法：
    python manage.py migrate_dim_pref_b17 --dry-run   # 只打印，绝不写库
    python manage.py migrate_dim_pref_b17 --apply     # 先 dump 备份，再逐条改

迁移规则（逐档）：
  special_req
      LF：dim_pref.tuition_max 已有有效值(>0) ⇒ 直接删；否则 other 追加「学费低」
      NH：region_preference 非空 ⇒ 直接删；否则 other 追加「离家近」
      other 去重、保原序、最多 5 条
      PU 保留不动（另案归一化）
  career_goal
      None / '' / 缺失 ⇒ []
      字符串 'EM'     ⇒ ['EM']
      字符串 非法码    ⇒ []
      数组            ⇒ 过滤 CASE_CAREER 闭集、去重、保原序
  任一键无需变更 ⇒ 该档跳过（幂等，重跑输出 0 变更）

🔴 只改 preferences（JSONField），不动表结构、不动 raw_demand、不动 major/region。
"""
import json
import os
from datetime import datetime

from django.conf import settings
from django.core.management.base import BaseCommand

from workflow.models import StudentProfile

DROP_CODES = ('LF', 'NH')
CODE_TEXT = {'LF': '学费低', 'NH': '离家近'}
CAREER_SET = {'EM', 'PG', 'CS', 'EN', 'SA', 'UB'}


def _has_tuition(v):
    """tuition_max 有效值判定：None / 空串 / 0 / 非数字 一律视为无效"""
    if v is None:
        return False
    if isinstance(v, str):
        v = v.strip()
        if v == '':
            return False
    try:
        return float(v) > 0
    except (TypeError, ValueError):
        return False


def _career_list(raw):
    if isinstance(raw, (list, tuple)):
        out = []
        for x in raw:
            if isinstance(x, str) and x in CAREER_SET and x not in out:
                out.append(x)
        return out
    if isinstance(raw, str):
        return [raw] if raw in CAREER_SET else []
    return []


def migrate_one(pref):
    """返回 (new_pref, report)；report 为 None 表示该档无需改动"""
    dim = dict(pref.get('dim_pref') or {})
    sp = list(dim.get('special_req') or [])
    hit = [c for c in sp if c in DROP_CODES]

    other = [str(x).strip() for x in (dim.get('other') or []) if str(x).strip()]
    dropped, moved = [], []
    for code in hit:
        if code == 'LF' and _has_tuition(dim.get('tuition_max')):
            dropped.append(code)
            continue
        if code == 'NH' and (pref.get('region_preference') or []):
            dropped.append(code)
            continue
        txt = CODE_TEXT[code]
        if txt not in other:
            other.append(txt)
        moved.append(txt)

    new_sp = [c for c in sp if c not in DROP_CODES]
    new_other = other[:5]
    new_cg = _career_list(dim.get('career_goal'))

    changed = (new_sp != sp) or (new_other != list(dim.get('other') or [])) \
        or (new_cg != dim.get('career_goal'))
    if not changed:
        return pref, None

    dim['special_req'] = new_sp
    dim['other'] = new_other
    dim['career_goal'] = new_cg
    new_pref = dict(pref)
    new_pref['dim_pref'] = dim
    return new_pref, {'hit': hit, 'dropped': dropped, 'moved': moved,
                      'special_req': new_sp, 'other': new_other, 'career_goal': new_cg}


class Command(BaseCommand):
    help = 'dim_pref 两项契约调整存量迁移（BE-W17-4）'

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
            self.stdout.write('  special_req hit      : %s' % rep['hit'])
            self.stdout.write('  dropped(已承载)      : %s' % rep['dropped'])
            self.stdout.write('  moved -> other       : %s' % rep['moved'])
            self.stdout.write('  special_req  after   : %s' % rep['special_req'])
            self.stdout.write('  other        after   : %s' % json.dumps(rep['other'], ensure_ascii=False))
            self.stdout.write('  career_goal  after   : %s' % rep['career_goal'])

        if opts['dry_run']:
            self.stdout.write(self.style.WARNING('dry-run：未写库。'))
            return
        if not rows:
            self.stdout.write(self.style.SUCCESS('无需要迁移的档案，0 变更。'))
            return

        stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        backup_dir = os.path.join(str(settings.BASE_DIR), 'logs', 'backup')
        os.makedirs(backup_dir, exist_ok=True)
        backup_path = os.path.join(backup_dir, 'preferences_before_dim_pref_b17_%s.json' % stamp)
        with open(backup_path, 'w', encoding='utf-8') as f:
            json.dump({str(p.id): (p.preferences or {}) for p, _, _ in rows},
                      f, ensure_ascii=False, indent=2, default=str)
        self.stdout.write('备份已写：%s' % backup_path)

        for p, new_pref, _ in rows:
            p.preferences = new_pref
            p.save(update_fields=['preferences'])

        self.stdout.write(self.style.SUCCESS('已迁移 %d 条。' % len(rows)))
