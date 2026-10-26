"""M4-3-OC-9b B 段 验收探针 第 2 部分：判据 3/4/5/6/8/9/11/12/13

全部写库操作包在 transaction.atomic() 内并回滚。
"""
import json
from django.db import transaction
from django.core.management import call_command
from workflow.models import ExamYearParam as P

PASS = 0
FAIL = 0
SKIP = 0
LINES = []


def chk(name, cond, detail='', skip=False):
    global PASS, FAIL, SKIP
    if skip:
        SKIP += 1
        LINES.append(f"[SKIP] {name}" + (f"  |  {detail}" if detail else ''))
        return
    ok = bool(cond)
    if ok:
        PASS += 1
    else:
        FAIL += 1
    LINES.append(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f"  |  {detail}" if detail else ''))


print('#' * 78)
print('# 判据 4：三态齐备')
sc = [c[0] for c in P.STATUS_CHOICES]
chk('STATUS_CHOICES 恰为 auto/needs_mark/reviewed 三项', sc == ['auto', 'needs_mark', 'reviewed'], str(sc))

print('# 判据 6：无被撤字段')
fields = [f.name for f in P._meta.get_fields()]
banned = [f for f in fields if f.startswith('entry_verified') or f.startswith('source_document')]
chk('模型无 entry_verified* / source_document*', not banned, 'banned=%s' % banned)

print('# 判据 3：粒度（一行一参数）')
ut = P._meta.unique_together
chk('unique_together 为四元组',
    tuple(map(tuple, ut)) == (('exam_type', 'candidate_type', 'admission_year', 'param_key'),), str(ut))

with transaction.atomic():
    T = dict(exam_type='GK', candidate_type='WL', admission_year=2026)
    a = P.objects.filter(**T, param_key='k_conversion').first()
    b = P.objects.filter(**T, param_key='benke_line_score').first()
    chk('同组合两行独立存在', a is not None and b is not None,
        'k_conversion pk=%s / benke_line_score pk=%s' % (getattr(a, 'pk', None), getattr(b, 'pk', None)))
    if a and b:
        old_b_status, old_b_sugg = b.status, b.suggested_value
        P.objects.filter(pk=a.pk).update(status=P.STATUS_REVIEWED, reviewed_value={'pm': 1})
        b.refresh_from_db()
        chk('改一行不影响另一行（粒度隔离）',
            (b.status, b.suggested_value) == (old_b_status, old_b_sugg),
            'b.status=%s 未变' % b.status)

    print('# 判据 5：两值分列（覆盖 reviewed_value 时 suggested_value 逐字不变）')
    if a:
        a.refresh_from_db()
        before_s = json.loads(json.dumps(a.suggested_value))
        P.objects.filter(pk=a.pk).update(reviewed_value={'pm': 2, 'x': 'y'})
        a.refresh_from_db()
        chk('覆盖 reviewed_value 后 suggested_value 逐字不变',
            json.loads(json.dumps(a.suggested_value)) == before_s,
            'suggested=%r' % (a.suggested_value,))

    print('# 判据 13：命令幂等（连跑两次）')
    n0 = P.objects.count()
    call_command('derive_exam_params', exam_type='GK', candidate_type='WL', year=2026,
                 allow_ref_fallback=True)
    snap1 = {r.pk: (r.status, json.dumps(r.suggested_value, sort_keys=True),
                    json.dumps(r.reviewed_value, sort_keys=True)) for r in P.objects.all()}
    n1 = P.objects.count()
    call_command('derive_exam_params', exam_type='GK', candidate_type='WL', year=2026,
                 allow_ref_fallback=True)
    snap2 = {r.pk: (r.status, json.dumps(r.suggested_value, sort_keys=True),
                    json.dumps(r.reviewed_value, sort_keys=True)) for r in P.objects.all()}
    n2 = P.objects.count()
    chk('两次运行行数不变', n0 == n1 == n2, 'rows %d -> %d -> %d' % (n0, n1, n2))
    chk('两次运行后 status/suggested/reviewed 逐行相同（幂等）', snap1 == snap2,
        'diff_keys=%s' % (list({k for k in snap1 if snap1.get(k) != snap2.get(k)})[:3]))

    transaction.set_rollback(True)

print('# 判据 12：calc_snapshot 合约')
r = P.objects.filter(exam_type='GK', candidate_type='WL', admission_year=2026,
                     param_key='k_conversion').first()
if r:
    snap = r.calc_snapshot or {}
    need = ['generated_at', 'entry', 'diag', 'bench', 'missing']
    chk('calc_snapshot 五键齐备', all(k in snap for k in need), 'keys=%s' % sorted(snap))
    dg = snap.get('diag') or {}
    chk('k_conversion 的 diag 含 k_plan/k_pop/k_suggest/k_mode',
        all(k in dg for k in ('k_plan', 'k_pop', 'k_suggest', 'k_mode')),
        'diag_keys=%s' % sorted(dg)[:10])
else:
    chk('k_conversion 行存在', False)

ve = P.objects.filter(exam_type='VE', candidate_type='GS', param_key='ve_pub_low_score',
                      admission_year=2025).first()
if ve:
    alt = ((ve.calc_snapshot or {}).get('entry') or {}).get('alt')
    chk('VE 行 calc_snapshot.entry.alt 存在', isinstance(alt, dict),
        'key=%s year=%s alt_keys=%s' % (ve.param_key, ve.admission_year,
                                        sorted(alt) if isinstance(alt, dict) else alt))
    if isinstance(alt, dict) and 'gap_trimmed' in alt:
        chk('VE alt 含 gap_trimmed/gap_threshold/excluded_values',
            all(k in alt for k in ('gap_trimmed', 'gap_threshold', 'excluded_values')),
            'alt_keys=%s' % sorted(alt))
    else:
        chk('VE alt 含 gap_trimmed 三键', False, skip=False,
            detail='未找到含 gap_trimmed 的 VE 行（可能该键在 ve_pub_low_score 且年份非 2023-2025）')
else:
    chk('VE/GS 有 calc_snapshot 行', False, detail='表内无 VE 行（IDE 造数可能只覆盖 GK）')

print('# 判据 9：权限 diff 唯一（由 git 侧核，此处仅查代码行数）')
import subprocess
try:
    out = subprocess.check_output(['git', 'show', '--stat', '--oneline', 'HEAD'],
                                  cwd='E:/Django/LzyGaokaoHelper-v2', text=True)
    files = [ln for ln in out.splitlines() if '|' in ln]
    perm = [ln for ln in files if 'init_permissions' in ln]
    chk('init_permissions.py 仅 +1 行', perm and '+ 1' in perm[0].replace('+1', '+ 1') or (perm and '1 +' in perm[0]),
        perm[0].strip() if perm else 'not found')
except Exception as e:
    chk('git stat 可读', False, str(e))

print()
print('#' * 78)
for ln in LINES:
    print(ln)
print('#' * 78)
print('PASS=%d  FAIL=%d  SKIP=%d' % (PASS, FAIL, SKIP))
print('#' * 78)
