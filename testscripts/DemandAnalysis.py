# 请将代码复制至Python控制台（Django Shell）执行
from workflow.models import Student
from ai_analysis.services.DemandAnalysisDispatcher import DemandAnalysisDispatcher

# 1. 获取目标考生及其档案
student = Student.objects.get(id=2) # 运行前请修改考生ID
profile = student.profile

# 2. 提取原始需求文本
text = profile.raw_demand
print(f"正在分析考生 [{student.name}] 的需求: {text[:50]}...")

# 3. 调用调度器执行分析
dispatcher = DemandAnalysisDispatcher()
result = dispatcher.analyze(student_id=student.id, text=text)

# 4. 查看分析结果元数据
print(f"分析策略: {result['metadata']['src']}")
print(f"耗时: {result['metadata'].get('duration', 'N/A')} 秒")

# 5. 将分析结果回写至数据库
profile.preferences = result
profile.save()
print("分析结果已成功保存至档案。")