"""
Lzy高招咨询业务智能平台 综合配置文件
"""
import os
import sys
from pathlib import Pathfrom dotenv import load_dotenv
from import_export.formats.base_formats import CSV,XLSX
from datetime import timedelta

LZYGAOKAOHEPLER_VER = '2.0.20261018'

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / '.env')
# 系统运行配置
SITE_NAME = 'Lzy高招咨询业务智能平台' # 网站名称

# 允许的域名
ALLOWED_HOSTS = ['www.lzygaokaohelper.com']

# CSRF 相关配置
CSRF_TRUSTED_ORIGINS = [
    'http://www.lzygaokaohelper.com:5666',
]
CSRF_COOKIE_HTTPONLY = False
CSRF_USE_SESSIONS = False

# 跨域请求配置
CORS_ALLOWED_ORIGINS = [
    "http://www.lzygaokaohelper.com:5666"
]

# 如果需要支持凭证（Cookies）
CORS_ALLOW_CREDENTIALS = True


# 数据库配置
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": "lzygaokaohelper-v2",
        "USER": "lzy20021010",
        "PASSWORD": os.getenv('DB_PASSWORD', ''),
        "HOST": "localhost",
        "PORT": "3306",
    }
}

# 日志配置
LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'json': {
            '()': 'pythonjsonlogger.jsonlogger.JsonFormatter',
            'format': '%(asctime)s %(name)s %(levelname)s %(funcName)s %(lineno)d %(message)s'
        },
        'simple': {
            'format': '{levelname} {message}',
            'style': '{',
        }
    },
    'handlers': {
        'module_file': {
            'level': 'INFO',
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': 'logs/modules.log',
            'maxBytes': 10 * 1024 * 1024,  # 10MB
            'backupCount': 5,
            'formatter': 'json'
        },
        'ai_model_file': {
            'level': 'INFO',
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': 'logs/ai_models.log',
            'maxBytes': 20 * 1024 * 1024,
            'backupCount': 10,
            'formatter': 'json'
        },
        'console': {
            'level': 'DEBUG',
            'class': 'logging.StreamHandler',
            'formatter': 'simple'
        },
    },
    'loggers': {
        # -----------------------------
        # AI 核心模型服务（高频、关键路径）
        # -----------------------------
        'BERTAnalyzer': {
            'handlers': ['ai_model_file'],
            'level': 'INFO',
            'propagate': False,
        },
        'LightGBMPredictor': {
            'handlers': ['ai_model_file'],
            'level': 'INFO',
            'propagate': False,
        },
        'QwenAnalyzer': {
            'handlers': ['ai_model_file'],
            'level': 'INFO',
            'propagate': False,
        },

        # -----------------------------
        # 所有业务模块通用路由
        # -----------------------------
        'ai_analysis': {
            'handlers': ['module_file'],
            'level': 'INFO',
            'propagate': True,
        },
        'core_data': {
            'handlers': ['module_file'],
            'level': 'INFO',
            'propagate': True,
        },
        'user_role': {
            'handlers': ['module_file'],
            'level': 'INFO',
            'propagate': True,
        },
        'workflow': {
            'handlers': ['module_file'],
            'level': 'INFO',
            'propagate': True,
        },
        'common.utils.CacheManager': {
            'handlers': ['module_file'],
            'level': 'INFO',
            'propagate': False,
        },

        # -----------------------------
        # Django 核心日志
        # -----------------------------
        'django': {
            'handlers': ['module_file', 'console'],
            'level': 'INFO',
            'propagate': True,
        },
    }
}

# Redis 缓存配置
REDIS_HOST = '127.0.0.1'
REDIS_PORT = 6379
REDIS_DB = 0
REDIS_PASSWORD = os.getenv('REDIS_PASSWORD', '')

CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": f"redis://{REDIS_HOST}:{REDIS_PORT}/{REDIS_DB}",
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
            "PASSWORD": REDIS_PASSWORD,
            "SOCKET_CONNECT_TIMEOUT": 5,
            "SOCKET_TIMEOUT": 5,
            "CONNECTION_POOL_KWARGS": {
                "max_connections": 50,
                "retry_on_timeout": True,
            },
            "COMPRESSOR": "django_redis.compressors.zlib.ZlibCompressor",
        },
        "KEY_PREFIX": "lzygaokaohepler_",
        "VERSION": 1,
        "TIMEOUT": 300,  # 默认 5 分钟过期
    }
}

CACHE_TIMEOUT = {# 各模块缓存配置（可自定义过期时间）
    'default': 300,  # 默认 5 分钟
    'core_data': 3600,  # 核心数据 1 小时
    'workflow': 600,  # 工作流数据 10 分钟
    'ai_analysis': 7200,  # AI 分析结果 2 小时
    'user_role': 1800,  # 用户角色 30 分钟
    'session': 86400 * 7,  # 会话 7 天
}

SESSION_ENGINE = "django.contrib.sessions.backends.cache" # Session 引擎使用 Redis
SESSION_CACHE_ALIAS = "default"
SESSION_COOKIE_AGE = 86400 * 7  # 7 天

# 阿里云百炼配置
ALIYUN_BAILIAN_CONFIG = {
    'API_KEY': os.getenv('ALIYUN_API_KEY', ''),  # 建议从环境变量读取：os.getenv('ALIYUN_API_KEY')
    'DEFAULT_MODEL': 'qwen3.5-plus',  # 默认使用千问 Plus 模型
    'MODELS': {
        'flash': 'qwen3.5-flash',  # 速度快，成本低
        'plus': 'qwen3.5-plus',  # 理解能力强
        'max': 'qwen3-max',  # 最强模型
    },
    'TIMEOUT': 30,  # API 调用超时时间（秒）
    'MAX_RETRIES': 3,  # 最大重试次数
    'TEMPERATURE': 0.1,  # 生成随机性（0-1，越低越稳定）
    'MAX_TOKENS': 1000,  # 最大生成 token 数
}

# AI 分析配置
AI_ANALYSIS_CONFIG = {
    'enabled': True,  # 是否启用 AI 分析
    'primary_strategy': 'qwen',  # 主要策略：'qwen' | 'bert' | 'hybrid'
    'fallback_enabled': True,  # 是否启用降级策略
    'fallback_order': ['qwen', 'bert', 'rule'],  # 降级顺序

    # BERT 模型配置
    'bert': {
        'model_name': 'bert-base-chinese',
        'cache_dir': str(BASE_DIR / 'ai_models' / 'bert_cache'),  # 模型缓存目录
        'custom_model_path': None,  # 微调后的模型路径（如果有），例如：str(BASE_DIR / 'ai_models' / 'bert_finetuned')
        'use_gpu': False,  # 是否使用 GPU
        'gpu_id': 0,  # GPU 设备 ID
        'batch_size': 16,
        'max_seq_length': 512,
        'device': 'cpu',  # 'cpu' 或 'cuda'
    },
    
    # 录取概率预测配置（LightGBM）
    'prediction': {
        'model_dir': str(BASE_DIR / 'ai_models' / 'lightgbm'),  # LightGBM 模型文件目录
        'default_model_gk': 'gk_final_20260316.pkl',  # 普通高考默认模型
        'default_model_ve': 've_final_20260316.pkl',  # 高职分类默认模型
        'feature_version': 'v1',  # 特征工程版本
        'min_confidence': 0.6,  # 最小置信度阈值
        'cache_predictions': True,  # 是否缓存预测结果
        'gradient_thresholds': {  # 冲稳保梯度阈值
            'rush': {'min': 0.0, 'max': 0.4},      # 冲刺：概率 < 0.4
            'stable': {'min': 0.4, 'max': 0.7},    # 稳妥：0.4 <= 概率 < 0.7
            'safe': {'min': 0.7, 'max': 1.0},      # 保底：概率 >= 0.7
        },
    },
    
    # 缓存配置
    'cache': {
        'enabled': True,
        'expire_seconds': 7200,  # 2 小时
        'prefix': 'ai_analysis:demand:',
    },
    
    # 性能优化
    'optimization': {
        'use_onnx': False,  # 是否使用 ONNX 加速
        'preload_model': True,  # 启动时预加载模型（BERT）
        'connection_pool_size': 50,  # Redis 连接池大小
    },
    
    # 日志与监控
    'logging': {
        'log_requests': True,  # 记录请求日志
        'log_responses': False,  # 记录响应内容（注意隐私）
        'log_performance': True,  # 记录性能指标
        'slow_threshold': 2.0,  # 慢查询阈值（秒）
    },
}

#其他配置

#以下为Django项目配置，如无需要请勿修改
"""
Django settings for LzyGaokaoHelper project.

Generated by 'django-admin startproject' using Django 6.0.1.

For more information on this file, see
https://docs.djangoproject.com/en/6.0/topics/settings/

For the full list of settings and their values, see
https://docs.djangoproject.com/en/6.0/ref/settings/
"""
# Quick-start development settings - unsuitable for production
# See https://docs.djangoproject.com/en/6.0/howto/deployment/checklist/

# SECURITY WARNING: keep the secret key used in production secret!
SECRET_KEY = os.getenv('DJANGO_SECRET_KEY', '')

# SECURITY WARNING: don't run with debug turned on in production!
DEBUG = True

# Application definition
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "guardian",
    "import_export",
    "rest_framework",
    "rest_framework.authtoken",
    "common",
    "core_data",
    "user_role",
    "workflow",
    "ai_analysis"
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "corsheaders.middleware.CorsMiddleware"
]
ROOT_URLCONF = "LzyGaokaoHelper.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / 'templates']
        ,
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]
WSGI_APPLICATION = "LzyGaokaoHelper.wsgi.application"

# Database
# https://docs.djangoproject.com/en/6.0/ref/settings/#databases

# Password validation
# https://docs.djangoproject.com/en/6.0/ref/settings/#auth-password-validators
AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

# Internationalization
# https://docs.djangoproject.com/en/6.0/topics/i18n/
LANGUAGE_CODE = "zh-Hans"
TIME_ZONE = "Asia/Shanghai"
USE_I18N = True
USE_TZ = True

# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/6.0/howto/static-files/
STATIC_URL = '/static/'
STATICFILES_DIRS = [
    BASE_DIR / "static",
]

# Django-import-export库配置
IMPORT_EXPORT_USE_TRANSACTIONS = True  # 在数据导入中使用数据库事务，以确保安全
IMPORT_EXPORT_SKIP_ADMIN_CONFIRM = True # 在导入数据的时候，不需要确认过程
IMPORT_EXPORT_IMPORT_IGNORE_BLANK_LINES = True  # 在导入Excel时，忽略空行
IMPORT_EXPORT_FORMATS = [CSV, XLSX] # 允许导入导出的格式

# 禁用 Django Admin 日志记录（避免与自定义用户模型 SystemUser 冲突）
ADMIN_LOG_ENABLED = False  # 完全禁用 Admin 日志

# 身份验证后端配置
AUTHENTICATION_BACKENDS = (
    'django.contrib.auth.backends.ModelBackend',
    'guardian.backends.ObjectPermissionBackend',
)
AUTH_USER_MODEL = 'user_role.SystemUser'
ANONYMOUS_USER_NAME = None

# REST 框架配置
REST_FRAMEWORK = {
    'DEFAULT_PERMISSION_CLASSES': [
        'rest_framework.permissions.IsAuthenticated',
    ],
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'rest_framework.authentication.SessionAuthentication',
        'rest_framework.authentication.TokenAuthentication',
        # 'rest_framework.authentication.BasicAuthentication',
    ],
    'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination',
    'PAGE_SIZE': 20
}

# Workflow模块权限控制
WORKFLOW_PERMISSIONS = {
    'ALLOWED_ROLES': ['SA', 'IA', 'CS'],  # 允许访问的角色
    'DENIED_ROLES': ['AS'],               # 拒绝访问的角色
    'CONSULTANT_RESTRICTED_VIEWS': [      # 咨询师受限制的视图
        'StudentDetailView',
        'StudentProfileView',
        'StudentOrderListView',
        'ServiceProgressView',
        'StudentPlanListView'
    ]
}

# Token过期时间设置（可选）
TOKEN_EXPIRE_TIME = timedelta(days=7)

# 测试配置 - 强制使用当前数据库
if 'test' in sys.argv:
    # 完全覆盖数据库配置
    DATABASES['default'].update({
        'TEST': {
            'NAME': 'lzygaokaohelper',  # 明确指定使用当前数据库名
            'CREATE_DB': False,
        }
    })


