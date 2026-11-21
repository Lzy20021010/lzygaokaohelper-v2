from django.urls import path, include
from rest_framework.routers import DefaultRouter
from . import views
from .views.DashboardSummaryView import DashboardSummaryView

# 创建路由器
router = DefaultRouter()

urlpatterns = [
    # 学生相关API
    path('api/students/', views.StudentListView.as_view(), name='student-list'),
    path('api/students/<int:pk>/', views.StudentDetailView.as_view(), name='student-detail'),
    
    # 学生档案API
    path('api/students/<int:student_pk>/profile/', views.StudentProfileView.as_view(), name='student-profile'),
    
    # 订单相关API
    path('api/students/<int:student_pk>/orders/', views.StudentOrderListView.as_view(), name='student-orders'),
    path('api/orders/<int:pk>/', views.OrderDetailView.as_view(), name='order-detail'),
    path('api/orders/<int:order_id>/payments/', views.PaymentListView.as_view(), name='order-payments'),
    path('api/payments/<int:pk>/', views.PaymentDetailView.as_view(), name='payment-detail'),
    
    # 考生进度（派生事实：是否已付清）
    path('api/students/<int:student_pk>/progress/', views.StudentProgressView.as_view(), name='student-progress'),
    
    # 志愿方案API
    path('api/students/<int:student_pk>/plans/', views.StudentPlanListView.as_view(), name='student-plans'),
    path('api/plans/<int:pk>/', views.PlanDetailView.as_view(), name='plan-detail'),
    path('api/plans/<int:pk>/export', views.PlanExportView.as_view(), name='plan-export-no-slash'),
    path('api/plans/<int:pk>/export/', views.PlanExportView.as_view(), name='plan-export'),
    path('api/plans/<int:pk>/snapshots/', views.PlanSnapshotListView.as_view(), name='plan-snapshots'),
    path('api/plans/<int:pk>/rollback/', views.PlanRollbackView.as_view(), name='plan-rollback'),
    path('api/plans/<int:pk>/report/', views.PlanExportView.as_view(), name='plan-report'),
    # B 方案 BE-4：参考数据依据漂移检测与显式重算
    path('api/plans/<int:pk>/ref-basis-check/', views.RefBasisCheckView.as_view(), name='plan-ref-basis-check'),
    path('api/plans/<int:pk>/recalc-ref/', views.RefRecalcView.as_view(), name='plan-recalc-ref'),
    
    # 批量操作API
    path('api/plans/batch-export/', views.BatchExportView.as_view(), name='batch-export'),

    # 考情参数审定API（M4-3-OC-9c）
    path('api/exam-params/', views.ExamYearParamListView.as_view(), name='exam-param-list'),
    path('api/exam-params/<int:pk>/review/', views.ExamYearParamReviewView.as_view(), name='exam-param-review'),
    path('api/exam-params/recalculate/', views.ExamYearParamRecalcView.as_view(), name='exam-param-recalculate'),

    # 服务产品API（产品管理立项 2026-11-16）
    path('api/products/', views.ProductListView.as_view(), name='product-list'),
    path('api/products/<int:pk>/', views.ProductDetailView.as_view(), name='product-detail'),

    # 仪表盘只读聚合（BE-W21-59）
    path('api/dashboard/summary/', DashboardSummaryView.as_view(), name='dashboard-summary'),

    # 测试API端点
    path('api/test/', views.TestWorkflowAPI.as_view(), name='test-api'),

    # 注册路由器URL（如果需要ViewSet）
    path('api/', include(router.urls)),
]
