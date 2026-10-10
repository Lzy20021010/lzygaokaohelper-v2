"""
dashscope 全局初始化（集中一处设置专属域名，禁止散落各调用点）。

背景（M2-4）：百炼平台业务空间专属域名迁移——仅改 base_http_api_url，
调用方式保持原生 SDK（MultiModalConversation / TextEmbedding）不变。
"""
import dashscope
from django.conf import settings


def setup_dashscope():
    base = settings.ALIYUN_BAILIAN_CONFIG.get('BASE_URL')
    if base:
        dashscope.base_http_api_url = base
