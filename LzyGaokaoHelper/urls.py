"""
Lzy高招咨询业务智能平台 URL配置文件
"""
from django.contrib import admin
from django.urls import path, include

urlpatterns = [
    path("control/", admin.site.urls),
    path('core_data/', include('core_data.urls')),
    path('user_role/', include('user_role.urls')),
    path('workflow/', include('workflow.urls')),
    path('ai_analysis/', include('ai_analysis.urls')),
    path('rag/', include('rag.urls')),
    path('agent/', include('agent.urls')),
]

#以下为Django项目配置，如无需要请勿修改
"""
URL configuration for LzyGaokaoHelper project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.0/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""


