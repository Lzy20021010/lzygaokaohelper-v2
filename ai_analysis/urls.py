from django.urls import path
from .views import *

urlpatterns = [
    # 需求量化API
    path('api/demand-analysis/<int:student_id>/', DemandAnalysisView.as_view(), name='demand-analysis-detail'),
    path('api/demand-analysis/', DemandAnalysisView.as_view(), name='demand-analysis'),

    # 录取概率预测API
    path('api/admission-prediction/', AdmissionPredictionView.as_view(), name='admission-prediction'),
    path('api/batch-prediction/', BatchPredictionView.as_view(), name='batch-prediction'),

    # 志愿方案生成API
    path('api/plan-generation/', PlanGenerationView.as_view(), name='plan-generation'),
    path('api/plan-generation/<int:student_id>/reference/', PlanReferenceView.as_view(), name='plan-reference'),

    # 志愿填报配置 API（只读：志愿上限，按考试类型）
    path('api/plan-config/', PlanConfigView.as_view(), name='plan-config'),

    # AIGC 报告生成 API
    path('api/report-generation/<int:plan_id>/', ReportGenerationView.as_view(), name='report-generation'),

    # AIGC 报告流式生成（SSE）
    path('api/report-stream/<int:plan_id>/', ReportStreamView.as_view(), name='report-stream'),

    # 分析记录API
    path('api/analysis-records/', AnalysisRecordView.as_view(), name='analysis-records'),
]