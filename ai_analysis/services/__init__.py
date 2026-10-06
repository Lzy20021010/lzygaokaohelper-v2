# BERT需求量化分析服务
from .BERTAnalyzer import BERTDemandAnalyzer

# 千问需求量化分析服务
from .QwenAnalyzer import QwenDemandAnalyzer

# 混合策略调度器
from .DemandAnalysisDispatcher import DemandAnalysisDispatcher

# 专业身份映射器
from .ProfessionalIdentityMapper import ProfessionalIdentityMapper

# LightGBM录取概率预测服务
from .ProbabilityPredictor import AdmissionProbabilityPredictor

# 匈牙利算法志愿方案生成服务
from .PlanGenerator import HungarianPlanGenerator

# AIGC报告生成服务
from .ReportGenerator import AIGCReportGenerator