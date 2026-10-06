from rest_framework.views import APIView
import logging

logger = logging.getLogger(__name__)

class BaseAIAnalysisView(APIView):
    """
    AI分析模块的基础视图类
    包含AI分析模块中所有视图共用的方法和属性
    """

    def _get_client_ip(self, request):
        """
        获取客户端真实IP地址
        支持 X-Forwarded-For 头部
        """
        x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
        if x_forwarded_for:
            ip = x_forwarded_for.split(',')[0]
        else:
            ip = request.META.get('REMOTE_ADDR')
        return ip
