# 请将代码复制至Python控制台（Django Shell）执行
from workflow.models import Student
from core_data.models import AdmissionMajorCode
from ai_analysis.services.ProbabilityPredictor import AdmissionProbabilityPredictor

# 1. 获取考生与目标专业对象
student = Student.objects.get(id=2) # 运行前请修改考生ID
major = AdmissionMajorCode.objects.get(id=164) # 运行前请修改目标专业ID

# 2. 初始化预测器并执行预测
predictor = AdmissionProbabilityPredictor()
result = predictor.predict(
    student=student,
    admission_major=major,
    year=2025
)

# 3. 输出预测详情
print(f"录取概率: {result['probability']}")
print(f"梯度建议: {result['gradient']}")
print(f"模型置信度: {result['confidence']}")