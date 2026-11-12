# -*- coding: utf-8 -*-
"""BE-W18-3：需求契约码值重编 —— 一次性清掉 `PR` 的多义纠缠。

裁定（Lzy 2026-11-12）：
  ① 10:15「PU 并入 school_nature」
  ② 11:0x「special_req 里的『体面』换其他缩略名表述，同时变更存量数据，PR 跟着一起删」
  ③ 11:4x「region_preference[].lvl 中的 PR 建议也换为其他表述」

为什么要重编 —— `PR` 一个码在三处三个意思：
    dim_pref.special_req            PR = 体面（考生特殊要求）
    dim_pref.school_nature          PR = 民办（院校属性）
    region_preference[].lvl         PR = 仅到省份（地域粒度）
同名不同义，模型抽取与人工核对都极易串味。重编后：

    special_req.PR        → DC(decent，体面)      ← 改码，语义保留
    special_req.PU        → 移入 school_nature    ← 归位（院校属性不属于特殊要求）
    region_preference.lvl PR → PV(province)       ← 改码，仍表「仅到省份」
    school_nature.PR      → 不动（民办，本就无歧义）

迁移规则（逐档，只动 preferences 内对应字段）：
    special_req 含 'PU'      ⇒ 删除；school_nature 不含 'PU' 时补入
    special_req 含 'PR'      ⇒ 改为 'DC'（同档已有 DC 则合并去重）
    region_preference[].lvl  ⇒ 'PR' 改为 'PV'（ci 保持 'CI'）
    三者皆无                 ⇒ 跳过（幂等，重跑 0 变更）

🔴 只改上述三处。禁碰：
   · school_nature 自身的 'PR'(民办) —— 只有 PU 允许补入
   · region_preference 的 prv / cty / pri / rsn
   · major_preference 的 lvl(EX/SC/CA) —— 与地域 lvl 无关
   · other / school_level / tuition_max / 表结构 / raw_demand

用法：
    python manage.py migrate_pref_code_recode --dry-run   # 只打印，绝不写库
    python manage.py migrate_pref_code_recode --apply     # 先 dump 备份，再逐条改
"""
import json
import os
from datetime import datetime

from django.conf import settings
from django.core.management.base import BaseCommand

from workflow.models import StudentProfile

SP_RENAME = {'PR': 'DC'}          # 体面：PR → DC
SP_MOVE_TO_NATURE = 'PU'          # 公办：special_req → school_nature
REGION_LVL_RENAME = {'PR': 'PV'}  # 地域粒度：仅到省份 PR → PV
NATURE_SET = {'PU', 'PR', 'SF', 'HM', 'OB'}


def _as_list(val):
    if isinstance(val, (list, tuple)):
        return [x for x in val if isinstance(x, str)]
    if isinstance(val, str):
        return [val] if val else []
    return []


def migrate_one(pref):
    """返回 (new_pref, rep)；无需变更时 rep 为 None。"""
    if not isinstance(pref, dict):
        return pref, None

    new_pref = dict(pref)
    rep = {
        'sp_before': None,
        'sp_after': None,
        'renamed': False,
        'moved': False,
        'sn_after': None,
        'sn_added': False,
        'reg_before': [],
        'reg_after': [],
    }
    changed = False

    # ---------- 1. dim_pref.special_req 两项归位 ----------
    dim = pref.get('dim_pref')
    if isinstance(dim, dict):
        raw_sp = dim.get('special_req')
        if isinstance(raw_sp, (list, tuple)):
            sp = [x for x in raw_sp if isinstance(x, str)]
            has_pr = 'PR' in sp
            has_pu = SP_MOVE_TO_NATURE in sp
            if has_pr or has_pu:
                new_sp = []
                for x in sp:
                    if x == SP_MOVE_TO_NATURE:
                        continue
                    y = SP_RENAME.get(x, x)
                    if y not in new_sp:
                        new_sp.append(y)

                sn = _as_list(dim.get('school_nature'))
                sn_added = False
                if has_pu and SP_MOVE_TO_NATURE not in sn:
                    sn = sorted(set(sn) | {SP_MOVE_TO_NATURE})
                    sn_added = True

                new_dim = dict(dim)
                new_dim['special_req'] = new_sp
                if has_pu:
                    new_dim['school_nature'] = sn
                new_pref['dim_pref'] = new_dim
                rep.update({
                    'sp_before': list(sp),
                    'sp_after': new_sp,
                    'renamed': has_pr,
                    'moved': has_pu,
                    'sn_after': sn,
                    'sn_added': sn_added,
                })
                changed = True

    # ---------- 2. region_preference[].lvl 改码 ----------
    regs = pref.get('region_preference')
    if isinstance(regs, list) and regs:
        new_regs = []
        touched = False
        for r in regs:
            if not isinstance(r, dict):
                new_regs.append(r)
                continue
            lv = r.get('lvl')
            if isinstance(lv, str) and lv in REGION_LVL_RENAME:
                nr = dict(r)
                nr['lvl'] = REGION_LVL_RENAME[lv]
                new_regs.append(nr)
                rep['reg_before'].append(lv)
                rep['reg_after'].append(nr['lvl'])
                touched = True
            else:
                new_regs.append(r)
        if touched:
            new_pref['region_preference'] = new_regs
            changed = True

    if not changed:
        return pref, None
    return new_pref, rep


class Command(BaseCommand):
    help = '需求契约码值重编：special_req 的 PU 归位、PR→DC、region lvl PR→PV（BE-W18-3）'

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
            new_pref, rep = migrate_one(p.preferences or {})
            if rep is None:
                skipped += 1
                continue
            rows.append((p, new_pref, rep))

        self.stdout.write('扫描 %d 条｜待改 %d 条｜跳过 %d 条（无 special_req PR·PU、无 region lvl PR）'
                          % (qs.count(), len(rows), skipped))
        for p, _, rep in rows:
            self.stdout.write('--- P%d / student=%s ---' % (p.id, p.student_id))
            if rep['sp_before'] is not None:
                self.stdout.write('  special_req before   : %s' % rep['sp_before'])
                self.stdout.write('  special_req  after   : %s' % rep['sp_after'])
            if rep['renamed']:
                self.stdout.write('  PR(体面)             : → DC')
            if rep['moved']:
                self.stdout.write('  school_nature after  : %s（%s）'
                                  % (rep['sn_after'],
                                     '补入 PU' if rep['sn_added'] else '原已含 PU'))
            if rep['reg_before']:
                self.stdout.write('  region lvl           : %s → %s（%d 条）'
                                  % ('/'.join(rep['reg_before']),
                                     '/'.join(rep['reg_after']),
                                     len(rep['reg_before'])))

        if opts['dry_run']:
            self.stdout.write(self.style.WARNING('dry-run：未写库。'))
            return
        if not rows:
            self.stdout.write(self.style.SUCCESS('无需要迁移的档案，0 变更。'))
            return

        stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        backup_dir = os.path.join(str(settings.BASE_DIR), 'logs', 'backup')
        os.makedirs(backup_dir, exist_ok=True)
        backup_path = os.path.join(backup_dir, 'preferences_before_code_recode_%s.json' % stamp)
        with open(backup_path, 'w', encoding='utf-8') as f:
            json.dump({str(p.id): (p.preferences or {}) for p, _, _ in rows},
                      f, ensure_ascii=False, indent=2, default=str)
        self.stdout.write('备份已写：%s' % backup_path)

        for p, new_pref, _ in rows:
            p.preferences = new_pref
            p.save(update_fields=['preferences'])
        self.stdout.write(self.style.SUCCESS('已迁移 %d 条。' % len(rows)))
