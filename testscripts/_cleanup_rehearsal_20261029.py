"""演练数据清理（2026-10-29 最终演练）：删除本轮探针产生的 sid=7 方案，恢复基线 Plan=16。"""
from workflow.models import Plan

TARGETS = [30, 31, 32, 33, 34]
qs = Plan.objects.filter(id__in=TARGETS)
print('待删：')
for p in qs:
    print(f'  id={p.id} sid={p.student_id} name={p.name} created={p.created_at:%Y-%m-%d %H:%M}')
# 安全闸：只删 sid=7 且创建于 2026-10-29 的
bad = [p.id for p in qs if p.student_id != 7 or p.created_at.strftime('%Y-%m-%d') != '2026-10-29']
assert not bad, f'安全闸拦截，非预期对象：{bad}'
res = qs.delete()
print('deleted:', res)
print('剩余 Plan 总数 =', Plan.objects.count())
print('sid=7 剩余 =', sorted(Plan.objects.filter(student_id=7).values_list('id', flat=True)))
