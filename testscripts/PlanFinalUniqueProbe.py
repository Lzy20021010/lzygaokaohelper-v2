# -*- coding: utf-8 -*-
"""
B4 验收探针 —— is_final「每考生至多一个终稿」

跑法（在后端仓根）：
    /d/ProgramData/anaconda3/envs/gaokao_v2_env/python.exe manage.py shell -c "$(cat testscripts/PlanFinalUniqueProbe.py)"

设计原则（红线 19 / 27）：
  1. 分两段：0.x 通路自检（B4 未落地时也应 PASS，用于证明探针本身有效）
            0.9 门禁（B4 未落地则 ABORT，绝不执行任何写操作）
            1.x 行为判据（仅门禁全过后执行）
  2. 所有写操作前后都有快照比对，末尾无条件复原
  3. 退出码：0=全过  2=门禁未过(ABORT，未写数据)  1=行为判据有 FAIL

判据清单（A=门禁 B=行为）：
  A0 无 token 访问 ⇒ 403（通路 + 权限拦截有效）
  A1 不存在的 plan id ⇒ 404（路由有效，非 500）
  A2 生成列 final_student_id 存在且 EXTRA 含 STORED GENERATED
  A3 唯一索引 uniq_plan_final_per_student 唯一且覆盖 final_student_id
  A4 存量无冲突：任何考生 is_final=True 的行数 <= 1
  B1 PATCH 某方案 is_final=True ⇒ 200
  B2 该考生 true 集合恰为 {该方案}（原终稿被自动置 false）
  B3 GET 原终稿详情 ⇒ is_final=False（回读确认，非只看库）
  B4 幂等：对同一方案重复 PATCH True ⇒ 200 且 true 集合不变
  B5 PATCH False ⇒ 200 且该考生 true 集合为空
  B6 复原后 true 集合回到基线
  B7 跨考生隔离：给另一考生设终稿，不波及本考生
  B8 save(update_fields=['name']) 不误触发清除终稿（关键坑位）
  B9 DB 层兜底：绕过 ORM 直插第二条 true ⇒ 被 1062 拦截
"""
import sys

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import connection, transaction
from django.db.models import Count
from rest_framework.test import APIClient

from workflow.models import Plan

# 探针坑位 1：shell 下 APIClient 的 Host 是 testserver，不加白名单全 400
_hosts = list(getattr(settings, 'ALLOWED_HOSTS', []) or [])
if 'testserver' not in _hosts:
    settings.ALLOWED_HOSTS = _hosts + ['testserver']

FAIL = []
ABORT = []


def ck(name, cond, detail=''):
    print(('  [PASS] ' if cond else '  [FAIL] ') + name + (('  | ' + str(detail)) if detail else ''))
    if not cond:
        FAIL.append(name)
    return cond


def gate(name, cond, detail=''):
    """门禁：不计入 FAIL，失败即 ABORT"""
    print(('  [GATE-OK] ' if cond else '  [GATE-BLOCK] ') + name + (('  | ' + str(detail)) if detail else ''))
    if not cond:
        ABORT.append(name)
    return cond


def true_ids(student_id):
    return sorted(Plan.objects.filter(student_id=student_id, is_final=True)
                  .values_list('id', flat=True))


SID = 6            # 主测试考生（14 份方案，基线终稿 id=13）
OTHER_SID = 2      # 跨考生隔离用


def main():
    print('=' * 72)
    print('B4 探针：is_final 每考生至多一个终稿')
    print('=' * 72)

    User = get_user_model()
    root = User.objects.filter(username='root').first()
    if root is None:
        print('  [ABORT] 找不到 root 账号，探针无法继续')
        return 2

    cli = APIClient()
    cli.force_authenticate(user=root)

    # ---------------- 阶段 0.1 通路自检（不依赖 B4） ----------------
    print('\n[阶段0.1] 通路自检（B4 未落地时也应 PASS）')
    anon = APIClient()          # 无凭证
    r = anon.patch('/workflow/api/plans/13/', {'is_final': True}, format='json')
    ck('A0 无 token PATCH ⇒ 403', r.status_code == 403, 'status=%s' % r.status_code)

    r = cli.patch('/workflow/api/plans/999999/', {'is_final': True}, format='json')
    ck('A1 不存在 id ⇒ 404', r.status_code == 404, 'status=%s' % r.status_code)

    # ---------------- 阶段 0.2 门禁（B4 未落地则 ABORT） ----------------
    print('\n[阶段0.2] 结构门禁')
    with connection.cursor() as c:
        c.execute(
            "SELECT EXTRA FROM information_schema.COLUMNS "
            "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='workflow_plan' "
            "AND COLUMN_NAME='final_student_id'"
        )
        row = c.fetchone()
    gate('A2 生成列 final_student_id 为 STORED GENERATED',
         bool(row) and 'STORED GENERATED' in (row[0] or '').upper(), row)

    with connection.cursor() as c:
        c.execute(
            "SELECT NON_UNIQUE, SEQ_IN_INDEX, COLUMN_NAME FROM information_schema.STATISTICS "
            "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='workflow_plan' "
            "AND INDEX_NAME='uniq_plan_final_per_student' ORDER BY SEQ_IN_INDEX"
        )
        idx = c.fetchall()
    gate('A3 唯一索引 uniq_plan_final_per_student(final_student_id)',
         bool(idx) and idx[0][0] == 0 and idx[0][2] == 'final_student_id', idx)

    dup = list(Plan.objects.filter(is_final=True)
               .values('student_id').annotate(n=Count('id')).filter(n__gt=1))
    gate('A4 存量无同考生多终稿', not dup, dup)

    if ABORT:
        print('\n' + '-' * 72)
        print('ABORT：门禁未通过 %r' % ABORT)
        print('  说明：B4 尚未落地（缺生成列/唯一索引），未执行任何写操作，数据零改动。')
        print('  若刚改完 model 未跑迁移，先执行 migrate 再重跑本探针。')
        print('  通路自检结果：%s' % ('全部 PASS' if not FAIL else 'FAIL=%r' % FAIL))
        print('-' * 72)
        return 2

    # ---------------- 阶段 1 行为判据 ----------------
    base6 = true_ids(SID)
    base_other = true_ids(OTHER_SID)
    print('\n[阶段1] 行为判据')
    print('  基线：考生%d 终稿=%r ｜ 考生%d 终稿=%r' % (SID, base6, OTHER_SID, base_other))

    plans6 = list(Plan.objects.filter(student_id=SID).order_by('id').values_list('id', flat=True))
    if not base6:
        print('  [ABORT] 考生%d 基线无终稿，无法验证「自动转移」' % SID)
        return 2
    src_final = base6[0]                                    # 原终稿，如 13
    target = next((p for p in plans6 if p != src_final), None)
    if target is None:
        print('  [ABORT] 考生%d 只有一个方案，无法验证互斥' % SID)
        return 2

    name_backup = {}
    try:
        # B1 / B2 / B3
        r = cli.patch('/workflow/api/plans/%d/' % target, {'is_final': True}, format='json')
        ck('B1 PATCH plan %d is_final=True ⇒ 200' % target, r.status_code == 200, 'status=%s' % r.status_code)
        ck('B2 考生%d 终稿集合恰为 {%d}' % (SID, target), true_ids(SID) == [target], true_ids(SID))

        r_old = cli.get('/workflow/api/plans/%d/' % src_final)
        old_final = (r_old.data.get('data') or {}).get('is_final') if r_old.status_code == 200 else None
        ck('B3 GET 原终稿 %d 回读 is_final=False' % src_final,
           r_old.status_code == 200 and old_final is False, 'status=%s is_final=%r' % (r_old.status_code, old_final))

        # B4 幂等
        r = cli.patch('/workflow/api/plans/%d/' % target, {'is_final': True}, format='json')
        ck('B4 重复置 True 幂等（200 且集合不变）',
           r.status_code == 200 and true_ids(SID) == [target], 'status=%s ids=%r' % (r.status_code, true_ids(SID)))

        # B5 置 False
        r = cli.patch('/workflow/api/plans/%d/' % target, {'is_final': False}, format='json')
        ck('B5 PATCH False ⇒ 200 且终稿集合为空',
           r.status_code == 200 and true_ids(SID) == [], 'ids=%r' % true_ids(SID))

        # B6 复原
        r = cli.patch('/workflow/api/plans/%d/' % src_final, {'is_final': True}, format='json')
        ck('B6 复原：%d 设回终稿 ⇒ 集合回到基线' % src_final,
           r.status_code == 200 and true_ids(SID) == base6, 'ids=%r baseline=%r' % (true_ids(SID), base6))

        # B7 跨考生隔离
        other_plans = list(Plan.objects.filter(student_id=OTHER_SID).values_list('id', flat=True))
        if other_plans:
            oid = other_plans[0]
            r = cli.patch('/workflow/api/plans/%d/' % oid, {'is_final': True}, format='json')
            ck('B7a 给考生%d 设终稿 ⇒ 200' % OTHER_SID, r.status_code == 200, 'status=%s' % r.status_code)
            ck('B7b 考生%d 终稿不受影响' % SID, true_ids(SID) == base6, true_ids(SID))
            cli.patch('/workflow/api/plans/%d/' % oid, {'is_final': False}, format='json')
        else:
            print('  [SKIP] B7 考生%d 无方案' % OTHER_SID)

        # B8 关键坑位：save(update_fields=['name']) 不得误清终稿
        p = Plan.objects.get(pk=src_final)
        name_backup[src_final] = p.name
        p.name = p.name + '_probe'
        p.save(update_fields=['name'])
        ck('B8a save(update_fields=[name]) 后本方案仍为终稿',
           Plan.objects.get(pk=src_final).is_final is True,
           Plan.objects.get(pk=src_final).is_final)
        ck('B8b 未误清其它方案终稿', true_ids(SID) == base6, true_ids(SID))

        # B9 DB 层兜底（唯一索引真的在拦，而不是只靠 ORM）
        blocked = False
        try:
            with connection.cursor() as c:
                c.execute(
                    "UPDATE workflow_plan SET is_final=1 WHERE id=%s", [target]
                )
        except Exception as e:
            blocked = '1062' in str(e) or 'Duplicate' in str(e)
        ck('B9 绕过 ORM 直写第二条 true ⇒ 被唯一索引拦截', blocked)
        if not blocked:
            # 兜底：把可能被写坏的状态拉回来
            Plan.objects.filter(pk=target).update(is_final=False)

    finally:
        # ---------- 无条件复原 ----------
        print('\n[复原]')
        try:
            Plan.objects.filter(student_id=SID, is_final=True).exclude(
                id__in=base6).update(is_final=False)
            for pid, nm in name_backup.items():
                Plan.objects.filter(pk=pid).update(name=nm)
            Plan.objects.filter(student_id=OTHER_SID, is_final=True).exclude(
                id__in=base_other).update(is_final=False)
            for pid in base6:
                Plan.objects.filter(pk=pid).update(is_final=True)
            for pid in base_other:
                Plan.objects.filter(pk=pid).update(is_final=True)
            print('  考生%d 终稿=%r (基线 %r)' % (SID, true_ids(SID), base6))
            print('  考生%d 终稿=%r (基线 %r)' % (OTHER_SID, true_ids(OTHER_SID), base_other))
            ok = true_ids(SID) == base6 and true_ids(OTHER_SID) == base_other
            print('  ' + ('[PASS] 数据已完全复原' if ok else '[FAIL] 复原不一致，须人工核查'))
            if not ok:
                FAIL.append('复原一致性')
        except Exception as e:
            print('  [FAIL] 复原异常：%r' % e)
            FAIL.append('复原异常')

    print('\n' + '=' * 72)
    if FAIL:
        print('结论：FAIL %d 项 → %r' % (len(FAIL), FAIL))
        return 1
    print('结论：全部 PASS')
    return 0


sys.exit(main())
