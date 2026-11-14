# 基础视图类
from .BaseAIAnalysisView import BaseAIAnalysisView

# 需求量化API
from .DemandAnalysisView import DemandAnalysisView

# 录取概率预测API
from .AdmissionPredictionView import AdmissionPredictionView
from .BatchPredictionView import BatchPredictionView

# 志愿方案生成API
from .PlanGenerationView import PlanGenerationView
from .PlanReferenceView import PlanReferenceView

# 志愿填报配置API（只读）
from .PlanConfigView import PlanConfigView

# AIGC志愿方案报告生成API
from .ReportGenerationView import ReportGenerationView

# 分析记录API
from .AnalysisRecordView import AnalysisRecordView

# AIGC 报告流式生成（SSE）
from .ReportStreamView import ReportStreamView
