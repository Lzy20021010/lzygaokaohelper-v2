"""M4-3-OC-9b B 段 运行时验收探针（PM 独立实测，2026-10-26）

验收重点：
  P-1 表结构落地（表名/唯一约束/索引）
  P-2 三态映射（derive 六态 -> 模型三态）
  P-3 🔴 判据 7：重算不覆盖审定值（reviewed_value / reviewed_by / reviewed_at / note / status 逐字不动，
                 仅 suggested_value 与算值侧跟随重算）
  P-4 effective_value 语义（reviewed -> reviewed_value；否则 suggested_value）

安全：全部操作包裹在 transaction.atomic() 内并 set_rollback(True)，跑完数据库零变化。

用法：
    /d/ProgramData/anaconda3/envs/gaokao_v2_env/python.exe manage.py shell < testscripts/probe_oc9b_b_verify_20261026.py
"""
import json
from django.db import transaction, connection
from django.core.management import call_command
from django.utils import timezone
from workflow.models import ExamYearParam as P

PASS = 0
FAIL = 0
LINES = []


def chk(name, cond, detail=''):
    global PASS, FAIL
    ok = bool(cond)
    if ok:
        PASS += 1
    else:
        FAIL += 1
    LINES.append(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  |  {detail}" if detail else ''))
    return ok


print('=' * 76)
print('P-1 表结构')
print('=' * 76)

tables = connection.introspection.table_names()
chk('表名为 workflow_examyearparam（无下划线）', 'workflow_examyearparam' in tables,
    'table_exists=%s' % ('workflow_examyearparam' in tables))
chk('不存在带下划线的错误表名 workflow_exam_year_param',
    'workflow_exam_year_param' not in tables)

cons = connection.introspection.get_constraints(connection.cursor(), 'workflow_examyearparam')
uniq = [k for k, v in cons.items() if v.get('unique') and sorted(v.get('columns') or []) ==
        sorted(['exam_type', 'candidate_type', 'admission_year', 'param_key'])]
chk('四元组唯一约束存在', len(uniq) >= 1, 'constraint=%s' % (uniq[0] if uniq else None))

idx_cols = [sorted(v.get('columns') or []) for v in cons.values()
            if (not v.get('unique')) and v.get('columns')]
chk('(admission_year, status) 联合索引存在',
    sorted(['admission_year', 'status']) in idx_cols,
    'found_indexes=%d' % len(idx_cols))

total = P.objects.count()
chk('表可查询（行数>=0）', total >= 0, 'rows=%d' % total)

print()
print('=' * 76)
print('P-2 三态映射（derive 六态 -> auto/needs_mark/reviewed）')
print('=' * 76)

from ai_analysis.management.commands.derive_exam_params import _STATUS_MAP, _model_status
from ai_analysis.services.ExamParamCalculator import (
    S_COMPUTED, S_NEEDS_MARK, S_MANUAL, S_UNAVAILABLE,
)

chk('computed -> auto', _STATUS_MAP.get(S_COMPUTED) == P.STATUS_AUTO)
chk('needs_mark -> needs_mark', _STATUS_MAP.get(S_NEEDS_MARK) == P.STATUS_NEEDS_MARK)
chk('manual -> needs_mark', _STATUS_MAP.get(S_MANUAL) == P.STATUS_NEEDS_MARK)
chk('unavailable -> needs_mark', _STATUS_MAP.get(S_UNAVAILABLE) == P.STATUS_NEEDS_MARK)
chk('未知状态回退 auto（or 兜底）', _model_status({}) == P.STATUS_AUTO,
    '_model_status({}) = %s' % _model_status({}))
chk('模型三态常量与预期一致',
    (P.STATUS_AUTO, P.STATUS_NEEDS_MARK, P.STATUS_REVIEWED) == ('auto', 'needs_mark', 'reviewed'))

print()
print('=' * 76)
print('P-3 判据 7：重算不覆盖审定值（事务内，跑完回滚）')
print('=' * 76)

TARGET = dict(exam_type='GK', candidate_type='WL', admission_year=2026)
SENTINEL_REVIEWED = {'v': 9999.5, 'pm': 'confirmed'}
SENTINEL_NOTE = 'PM验收探针标记-勿信'

with transaction.atomic():
    # 先保证该组合有数据（若表是空的先落一次）
    if not P.objects.filter(**TARGET).exists():
        call_command('derive_exam_params', exam_type='GK', candidate_type='WL', year=2026)

    row = P.objects.filter(**TARGET).order_by('param_key').first()
    chk('取到待测行', row is not None, 'pk=%s key=%s' % (getattr(row, 'pk', None),
                                                        getattr(row, 'param_key', None)))
    key = row.param_key
    before_suggested = row.suggested_value

    # 人为置为「已审定」
    P.objects.filter(pk=row.pk).update(
        status=P.STATUS_REVIEWED,
        reviewed_value=SENTINEL_REVIEWED,
        reviewed_at=timezone.now(),
        note=SENTINEL_NOTE,
    )
    row.refresh_from_db()
    chk('前置：已置 reviewed', row.status == P.STATUS_REVIEWED, 'status=%s' % row.status)
    frozen = {
        'status': row.status,
        'reviewed_value': json.loads(json.dumps(row.reviewed_value)),
        'reviewed_at': row.reviewed_at,
        'reviewed_by_id': row.reviewed_by_id,
        'note': row.note,
    }

    # 同组合同年份重跑
    call_command('derive_exam_params', exam_type='GK', candidate_type='WL', year=2026)

    after = P.objects.get(pk=row.pk)

    chk('🔴 review 值未被覆盖', after.reviewed_value == SENTINEL_REVIEWED,
        'reviewed_value=%s' % after.reviewed_value)
    chk('🔴 status 未被重置为 auto/needs_mark', after.status == frozen['status'],
        'status=%s (期望 %s)' % (after.status, frozen['status']))
    chk('🔴 note 未被清空', after.note == frozen['note'], 'note=%r' % after.note)
    chk('🔴 reviewed_at 未被改动', after.reviewed_at == frozen['reviewed_at'],
        'reviewed_at=%s' % after.reviewed_at)
    chk('🔴 reviewed_by 未被改动', after.reviewed_by_id == frozen['reviewed_by_id'],
        'reviewed_by_id=%s' % after.reviewed_by_id)
    chk('✅ suggested_value 允许被重算覆盖（算值侧应更新）',
        after.suggested_value is not None,
        'suggested: %r -> %r' % (before_suggested, after.suggested_value))
    chk('✅ calc_snapshot 已写入（算值侧跟随）',
        isinstance(after.calc_snapshot, dict) and 'entry' in after.calc_snapshot,
        'snapshot_keys=%s' % (sorted((after.calc_snapshot or {}).keys())))

    # P-4 effective_value
    chk('effective_value 在 reviewed 态返回 reviewed_value',
        after.effective_value == SENTINEL_REVIEWED,
        'effective_value=%s' % (after.effective_value,))

    P.objects.filter(pk=row.pk).update(status=P.STATUS_AUTO)
    auto_row = P.objects.get(pk=row.pk)
    chk('effective_value 在 auto 态返回 suggested_value',
        auto_row.effective_value == auto_row.suggested_value,
        'effective=%r suggested=%r' % (auto_row.effective_value, auto_row.suggested_value))

    transaction.set_rollback(True)   # 整体回滚，数据库零变化

after_rollback = P.objects.get(pk=row.pk) if row else None
chk('事务已回滚（reviewed_value 回到原值）',
    after_rollback is None or after_rollback.reviewed_value != SENTINEL_REVIEWED,
    'rollback_ok=%s' % (after_rollback is None or after_rollback.reviewed_value != SENTINEL_REVIEWED))

print()
print('=' * 76)
for ln in LINES:
    print(ln)
print('=' * 76)
print('PASS=%d  FAIL=%d' % (PASS, FAIL))
print('=' * 76)
