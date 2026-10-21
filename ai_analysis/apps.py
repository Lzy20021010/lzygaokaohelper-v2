from django.apps import AppConfig
from django.conf import settings
import logging

logger = logging.getLogger(__name__)

class AiAnalysisConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'ai_analysis'
    verbose_name = "智能分析"

    # 应用启动时的初始化工作
    def ready(self):
        # M4-4-OC-1：注册 PROMPT_VERSION 的 system check（错版号在启动期 fail-fast）。
        # 🔴 必须在本方法内 import：Django 只在 app 加载期收集 check 注册。
        from ai_analysis.prompts import checks  # noqa: F401
        # 检查 AI 分析功能是否启用
        if not getattr(settings, 'AI_ANALYSIS_CONFIG', {}).get('enabled', True):
            logger.info("⚠ AI 分析功能已禁用")
            return
        
        # 验证阿里云 API 配置
        self._validate_aliyun_config()
        
        logger.info("✓ AI 分析模块初始化完成")
    
    # 验证阿里云 API 配置
    def _validate_aliyun_config(self):
        try:
            api_key = settings.ALIYUN_BAILIAN_CONFIG.get('API_KEY')
            if not api_key:
                logger.warning("⚠ 未配置阿里云 API Key")
                logger.warning("  Qwen API 将无法使用，系统会自动降级到规则引擎")
            else:
                logger.info("✓ 阿里云 API 配置已验证")
        except Exception as e:
            logger.error(f"❌ 验证阿里云配置失败：{e}")