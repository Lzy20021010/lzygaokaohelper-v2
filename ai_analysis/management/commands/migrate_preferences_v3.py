# -*- coding: utf-8 -*-
"""BE-W16-2：存量 StudentProfile.preferences 迁移到 v3 契约（方案 §4.5）。

用法：
    python manage.py migrate_preferences_v3 --dry-run   # 只打印，绝不写库
    python manage.py migrate_preferences_v3 --apply     # 先 dump 备份，再逐条改

🔴 只改 preferences（JSONField），不动表结构、不动 raw_demand。
🔴 人工值优先：旧 dim_pref 里已有的非空值覆盖由 sch_type 推导的值，只填空缺键。
🔴 幂等：已是 v3 结构的档案直接跳过（重跑输出「0 变更」）。
"""
import json
import os
from datetime import datetime

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from ai_analysis.services.MajorCatalogIndex import get_major_index, levels_for_batch, resolve_major_name
from workflow.models import StudentProfile

NATURE_MAP = {'GA': 'PU', 'PR': 'PR', 'ZF': 'SF', 'HM': 'HM', 'OB': 'OB'}
NATURE_SET = {'PU', 'PR', 'SF', 'HM', 'OB'}
LEVEL_SET = {'UG', 'JC'}
CAT_SET = {'98', '21', 'DF'}
CAREER_SET = {'EM', 'PG', 'CS', 'EN', 'SA', 'UB'}
SPECIAL_SET = {'PA', 'HE', 'HS', 'ST', 'PR', 'MI', 'LI', 'PU'}
CAT6_SET = {'高本贯通', '定向专业', '闽台合作', '中外合作', '公费师范', '面向招生'}

LEGACY_KEYS = ('sch_type', 'score_req', 'exam_category', 'constraint_req',
               'risk_tol', 'duration', 'strategy', 'special_req', 'career_goal')
V3_TOP = {'major_preference', 'region_preference', 'dim_pref', 'metadata'}


def _place_majors(raw_rows, idx, levels=None):
    """专业偏好闭集归位（EX/SC/CA）＋按 name 去重。对不上 ⇒ dropped。"""
    placed, dropped, seen = [], [], set()
    for row in raw_rows or []:
        name = (row.get('name') or '').strip()
        if not name:
            continue
        if name in seen:
            dropped.append({'name': name, 'reason': 'duplicate'})
            continue
        pri = row.get('pri', 99)
        conf = row.get('conf', 0.5)
        hit = resolve_major_name(name, levels=levels)
        if hit:
            item = {'name': name, 'cat': hit[0], 'sub': hit[1], 'lvl': 'EX',
                    'pri': pri, 'conf': conf}
        elif idx['subs'].get(name):
            item = {'name': name, 'cat': idx['subs'][name], 'sub': name, 'lvl': 'SC',
                    'pri': pri, 'conf': conf}
        elif name in idx['cats']:
            item = {'name': name, 'cat': name, 'sub': '', 'lvl': 'CA',
                    'pri': pri, 'conf': conf}
        else:
            dropped.append({'name': name, 'reason': 'not_in_catalog'})
            continue
        seen.add(name)
        placed.append(item)
    return placed, dropped


def migrate_one(pref, idx):
    """返回 (new_pref, report)。report = {changed, forced, dropped, reason}"""
    pref = dict(pref or {})
    old_dim = dict(pref.get('dim_pref') or {})
    forced, dropped = [], []

    # ① sch_type 拆三份（办学性质 / 办学层次 / 院校类别）
    st = pref.get('sch_type')
    nature, level, scat = [], None, []
    if st in NATURE_MAP:
        nature = [NATURE_MAP[st]]
    elif st in LEVEL_SET:
        level = st
    elif st in CAT_SET:
        scat = [st]

    # ② 人工 dim_pref 优先：非空才覆盖
    manual_nature = [x for x in (old_dim.get('school_nature') or []) if x in NATURE_SET]
    if manual_nature:
        nature = manual_nature
    if old_dim.get('education_level') in LEVEL_SET:
        level = old_dim['education_level']
    manual_scat = [x for x in (old_dim.get('school_category') or []) if x in CAT_SET]
    if manual_scat:
        scat = manual_scat

    # ③ v3 口径：当前只服务专科批 ⇒ school_level 统一 JC（原值记 forced，不算丢弃）
    if level != 'JC':
        if level:
            forced.append({'field': 'school_level', 'from': level, 'to': 'JC',
                           'reason': '当前仅服务专科批（§4.6）'})
        level = 'JC'

    # ④ constraint_req 拆：招生类别 / 学费上限 / 其他
    cr = pref.get('constraint_req') or {}
    special = [x for x in (pref.get('special_req') or []) if x in SPECIAL_SET]
    other = [str(x).strip() for x in (old_dim.get('other') or []) if str(x).strip()]
    tp = cr.get('tuition_pref')
    if tp == 'LF' and 'LF' not in special:
        special.append('LF')
    elif tp == 'HT' and '学费高也可' not in other:
        other.append('学费高也可')          # v3 枚举无「高学费」，落 other 自由短句

    cand = [x for x in (old_dim.get('candidate_categories') or []) if x in CAT6_SET]
    if cr.get('target_region_only') and '定向专业' not in cand:
        cand.append('定向专业')              # Lzy 14:35 裁定：只折「定向专业」

    tuition = old_dim.get('tuition_max')
    if tuition is None:
        tuition = cr.get('tuition_max')
    try:
        tuition = int(tuition) if tuition is not None else None
    except (TypeError, ValueError):
        tuition = None
    if tuition is not None and tuition <= 0:
        tuition = None

    _cg = old_dim.get('career_goal')
    career = [x for x in (_cg if isinstance(_cg, (list, tuple)) else ([_cg] if _cg else []))
              if x in CAREER_SET]
    if not career:
        _legacy = pref.get('career_goal')
        career = [_legacy] if _legacy in CAREER_SET else []

    majors, drop_majors = _place_majors(pref.get('major_preference'), idx,
                                        levels=levels_for_batch((pref.get('metadata') or {}).get('batch')))
    dropped.extend(drop_majors)

    new_pref = {
        'major_preference': majors,
        'region_preference': pref.get('region_preference') or [],
        'dim_pref': {
            'school_nature': sorted(set(nature)),
            'school_level': level,
            'school_category': sorted(set(scat)),
            'candidate_categories': cand,
            'tuition_max': tuition,
            'career_goal': career,
            'special_req': sorted(set(special)),
            'other': other[:5],
        },
    }
    meta = dict(pref.get('metadata') or {})
    if meta:
        meta.setdefault('batch', 'ZK')       # 存量 metadata 全无 batch 键
        new_pref['metadata'] = meta

    return new_pref, {'forced': forced, 'dropped': dropped,
                      'changed': new_pref != pref}


def _is_v3(pref):
    """幂等判定：顶层键全在 v3 集合内 且 dim_pref 有 school_level。"""
    if not pref:
        return False
    if set(pref) - V3_TOP:
        return False
    return isinstance(pref.get('dim_pref'), dict) and 'school_level' in pref['dim_pref']


class Command(BaseCommand):
    help = '存量 preferences 迁移到 v3 契约（BE-W16-2）'

    def add_arguments(self, parser):
        g = parser.add_mutually_exclusive_group(required=True)
        g.add_argument('--dry-run', action='store_true', help='只打印变更，绝不写库')
        g.add_argument('--apply', action='store_true', help='先 dump 备份，再写库')
        parser.add_argument('--student-id', type=int, default=None,
                            help='只处理指定考生（调试用）')

    def handle(self, *args, **opts):
        idx = get_major_index()
        qs = StudentProfile.objects.all().select_related('student').order_by('id')
        if opts['student_id']:
            qs = qs.filter(student_id=opts['student_id'])

        rows, changed, skipped, forced_n, drop_n = [], [], [], 0, 0
        for p in qs:
            pref = p.preferences or {}
            if _is_v3(pref):
                skipped.append(p.id)
                continue
            if not pref:
                skipped.append(p.id)
                continue
            new_pref, rep = migrate_one(pref, idx)
            forced_n += len(rep['forced'])
            drop_n += len(rep['dropped'])
            rows.append((p, new_pref, rep))
            if rep['changed']:
                changed.append(p.id)

        self.stdout.write('扫描 %d 条｜待改 %d 条｜跳过 %d 条（已迁移/空）｜forced %d｜dropped %d'
                          % (qs.count(), len(changed), len(skipped), forced_n, drop_n))
        for p, new_pref, rep in rows:
            self.stdout.write('--- P%d / student=%s ---' % (p.id, p.student_id))
            self.stdout.write('  majors %d -> %d' % (
                len((p.preferences or {}).get('major_preference') or []),
                len(new_pref['major_preference'])))
            if rep['forced']:
                self.stdout.write('  forced : %s' % json.dumps(rep['forced'], ensure_ascii=False))
            if rep['dropped']:
                self.stdout.write('  dropped: %s' % json.dumps(rep['dropped'], ensure_ascii=False))
            self.stdout.write('  dim_pref: %s' % json.dumps(new_pref['dim_pref'], ensure_ascii=False))

        if opts['dry_run']:
            self.stdout.write(self.style.WARNING('dry-run：未写库。'))
            return

        if not changed:
            self.stdout.write(self.style.SUCCESS('全部已迁移，0 变更。'))
            return

        # 备份（logs/ 已在 .gitignore，不进仓）
        stamp = datetime.now().strftime('%Y%m%d_%H%M%S')
        backup_dir = os.path.join(str(settings.BASE_DIR), 'logs', 'backup')
        os.makedirs(backup_dir, exist_ok=True)
        backup_path = os.path.join(backup_dir, 'preferences_before_v3_%s.json' % stamp)
        with open(backup_path, 'w', encoding='utf-8') as f:
            json.dump({str(p.id): (p.preferences or {}) for p, _, _ in rows},
                      f, ensure_ascii=False, indent=2, default=str)
        self.stdout.write('备份已写：%s' % backup_path)

        for p, new_pref, rep in rows:
            if not rep['changed']:
                continue
            p.preferences = new_pref
            p.save(update_fields=['preferences'])

        left = sum(1 for k in LEGACY_KEYS
                   for p, _, _ in rows if k in (p.preferences or {}))
        self.stdout.write(self.style.SUCCESS(
            '已迁移 %d 条，跳过 %d 条。旧键残留 %d。' % (len(changed), len(skipped), left)))
