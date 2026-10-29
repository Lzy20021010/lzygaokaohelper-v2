"""
诊断：方案 content 中 score_gap 缺失分布（判定「代表分差 —」是偶发降级还是系统性缺陷）
只读，不写库。运行：manage.py shell -c "$(cat testscripts/DiagPlanScoreGap.py)"
"""
from workflow.models import Plan

print(f'{"plan":>5} {"sid":>4} {"rows":>5} {"null":>5} {"rate":>7}  created')
tot = nul_tot = 0
for p in Plan.objects.order_by('id'):
    c = p.content or {}
    plan = (c.get('optimal_plan') or []) if isinstance(c, dict) else []
    n = len(plan)
    nul = sum(1 for it in plan if not isinstance(it, dict) or it.get('score_gap') is None)
    tot += n
    nul_tot += nul
    rate = (nul / n * 100) if n else 0
    flag = '  <<<' if rate > 0 else ''
    print(f'{p.id:>5} {p.student_id:>4} {n:>5} {nul:>5} {rate:>6.1f}%  {getattr(p, "created_at", "")}{flag}')
print(f'--- 合计 optimal_plan 行数={tot} 空={nul_tot} ({nul_tot/tot*100:.1f}%) ---')
