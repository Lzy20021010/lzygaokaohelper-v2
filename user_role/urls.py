from django.urls import path
from rest_framework.authtoken.views import obtain_auth_token
from . import views

urlpatterns = [
    # 用户认证相关 API
    path('api/auth/login/', views.LoginView.as_view(), name='user-login'),
    path('api/auth/logout/', views.LogoutView.as_view(), name='user-logout'),
    path('api/auth/profile/', views.UserProfileView.as_view(), name='user-profile'),
    
    # 用户中心相关 API
    path('api/user/update-profile/', views.UserProfileView.as_view(), name='user-update-profile'),
    path('api/user/change-password/', views.ChangePasswordView.as_view(), name='user-change-password'),
    
    # 咨询师列表 API
    path('api/counselors/', views.CounselorListView.as_view(), name='counselor-list'),

    # 兼容 DRF 内置的 Token 认证 API
    path('api/auth/token/', obtain_auth_token, name='api-token-auth'),
]
