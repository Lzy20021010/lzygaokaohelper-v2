"""只读：列出当前 Plan 清单，用于演练后数据卫生核对（基线 Plan=16）。"""
from workflow.models import Plan
qs = Plan.objects.order_by('id')
print(f'总数={qs.count()}')
for p in qs:
    print(f'  id={p.id:>3} sid={p.student_id:>2} is_final={int(p.is_final)} name={(p.name or "")[:42]} created={p.created_at:%Y-%m-%d %H:%M}')
