# 请将代码复制至Python控制台（Django Shell）执行
from workflow.models import Student, Plan
from ai_analysis.services.PlanGenerator import HungarianPlanGenerator
from django.utils import timezone

# 1. 获取目标考生对象
student = Student.objects.get(id=2) # 运行前请修改考生ID

# 2. 初始化方案生成器并执行生成
generator = HungarianPlanGenerator()
# 注意：generate_optimal_plan 返回的是一个包含 optimal_plan 列表的字典
result_data = generator.generate_optimal_plan(student, risk_preference='balanced')

# 3. 将结果保存到数据库
plan = Plan.objects.create(
    student=student,
    name=f"AI智能推荐方案_{timezone.now().strftime('%Y%m%d_%H%M')}",
    type='AI',  # 标记为 AI 生成的方案
    content=result_data,  # 将整个结果字典存入 JSONField
    is_final=False,       # 初始状态为非最终版
    created_at=timezone.now()
)

# 4. 验证保存结果
print(f"方案已成功保存，ID: {plan.id}")
print(f"方案名称: {plan.name}")
print(f"包含志愿数: {len(plan.content.get('optimal_plan', []))}")