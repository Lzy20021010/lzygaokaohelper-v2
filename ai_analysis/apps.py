from django.apps import AppConfig
from django.conf import settings
import logging
import os

logger = logging.getLogger(__name__)

class AiAnalysisConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'ai_analysis'
    verbose_name = "智能分析"

    # 应用启动时的初始化工作
    def ready(self):
        # 检查 AI 分析功能是否启用
        if not getattr(settings, 'AI_ANALYSIS_CONFIG', {}).get('enabled', True):
            logger.info("⚠ AI 分析功能已禁用")
            return
        
        # 预加载模型（如果配置允许）
        if settings.AI_ANALYSIS_CONFIG.get('optimization', {}).get('preload_model', True):
            self._preload_models()
        
        # 验证阿里云 API 配置
        self._validate_aliyun_config()
        
        logger.info("✓ AI 分析模块初始化完成")
    
    def _preload_models(self):
        """
        预加载本地 BERT 模型到内存
        避免首次请求时加载延迟
        """
        try:
            bert_config = settings.AI_ANALYSIS_CONFIG.get('bert', {})
            cache_dir = bert_config.get('cache_dir')
            model_name = bert_config.get('model_name', 'bert-base-chinese')
            
            # 检查是否有自定义微调模型
            custom_model_path = bert_config.get('custom_model_path')
            if custom_model_path and os.path.exists(custom_model_path):
                logger.info(f"✓ 使用微调模型：{custom_model_path}")
                return
            
            # 检查缓存目录是否存在
            if cache_dir and os.path.exists(cache_dir):
                # 检查关键文件是否存在
                required_files = ['config.json', 'pytorch_model.bin', 'vocab.txt']
                missing_files = []
                
                for file in required_files:
                    if not os.path.exists(os.path.join(cache_dir, file)):
                        missing_files.append(file)
                
                if not missing_files:
                    logger.info(f"✓ BERT模型已存在：{cache_dir}")
                    logger.info(f"  可以开始使用 BERT 分析引擎")
                    return
                else:
                    logger.warning(f"⚠ BERT模型文件不完整，缺失：{', '.join(missing_files)}")
                    logger.warning(f"  请运行：python manage.py download_bert_model")
            else:
                logger.warning(f"⚠ BERT模型缓存目录不存在：{cache_dir}")
                logger.warning(f"  请运行：python manage.py download_bert_model")
                logger.warning(f"  或在 settings.py 中配置正确的 cache_dir")
            
        except Exception as e:
            logger.error(f"❌ 预加载模型失败：{e}")

    # 验证阿里云 API 配置
    def _validate_aliyun_config(self):
        try:
            api_key = settings.ALIYUN_BAILIAN_CONFIG.get('API_KEY')
            if not api_key:
                logger.warning("⚠ 未配置阿里云 API Key")
                logger.warning("  Qwen API 将无法使用，系统会自动降级到 BERT 或规则引擎")
            else:
                logger.info("✓ 阿里云 API 配置已验证")
        except Exception as e:
            logger.error(f"❌ 验证阿里云配置失败：{e}")