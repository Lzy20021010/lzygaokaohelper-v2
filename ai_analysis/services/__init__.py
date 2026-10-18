# 千问需求量化分析服务
from .QwenAnalyzer import QwenDemandAnalyzer

# 混合策略调度器
from .DemandAnalysisDispatcher import DemandAnalysisDispatcher

# 录取档位预测服务（等效分分差）
from .GradientPredictor import GradientPredictor

# 匈牙利算法志愿方案生成服务
from .PlanGenerator import HungarianPlanGenerator

# AIGC报告生成服务
from .ReportGenerator import AIGCReportGenerator
from .GradientCalculator import GradientCalculator, GradientParamsError

from .ScoreRankConverter import ScoreRankConverter
