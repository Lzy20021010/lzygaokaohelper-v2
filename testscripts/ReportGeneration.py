# 请将代码复制至Python控制台（Django Shell）执行
from workflow.models import Plan
from ai_analysis.services.ReportGenerator import AIGCReportGenerator

# 1. 获取已生成的志愿方案
plan = Plan.objects.get(id=2) # 运行前请修改志愿方案ID

# 2. 初始化生成器并生成解读报告 (IN: 方案解读)
generator = AIGCReportGenerator()
report = generator.generate_report(plan, report_type='IN')

# 3. 验证返回数据结构
print(f"报告标题: {report['title']}")
print(f"是否包含亮点: {len(report['highlights']) > 0}")
print(f"正文字数: {len(report['content'])}")

# 4. 获取报告文本和方案文件（运行前请修改相关参数）
# POST /workflow/api/plans/2/export/?export_format=pdf|word|excel
# curl -X POST "http://www.lzygaokaohelper.com:8000/workflow/api/plans/2/export/?export_format=pdf" -H "Authorization: Token <你的用户Token>" -o "志愿方案.pdf"
# curl -X POST "http://www.lzygaokaohelper.com:8000/workflow/api/plans/2/export/?export_format=word" -H "Authorization: Token <你的用户Token>" -o "志愿方案.docx"
# curl -X POST "http://www.lzygaokaohelper.com:8000/workflow/api/plans/2/export/?export_format=excel" -H "Authorization: Token <你的用户Token>" -o "志愿方案.xlsx"