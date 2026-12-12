"""
Lzy高招咨询业务智能平台 综合配置文件
"""
import os
import json
import sys
import tempfile
from pathlib import Path
from dotenv import load_dotenv
from django.core.exceptions import ImproperlyConfigured
from import_export.formats.base_formats import CSV,XLSX
from datetime import timedelta

LZYGAOKAOHEPLER_VER = '2.0.20261128'

# Build paths inside the project like this: BASE_DIR / 'subdir'.
BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / '.env')


def _env_bool(key, default):
    """env 布尔解析：未设置或空串 → default；否则按 1/true/yes/on 判定为真。"""
    raw = os.getenv(key)
    if raw is None or raw.strip() == '':
        return default
    return raw.strip().lower() in ('1', 'true', 'yes', 'on')


def _env_int(key, default):
    raw = os.getenv(key)
    if raw is None or raw.strip() == '':
        return default
    try:
        return int(raw.strip())
    except ValueError:
        raise ImproperlyConfigured(f'{key} 必须是整数，实际为 {raw!r}')


def _env_float(key, default):
    raw = os.getenv(key)
    if raw is None or raw.strip() == '':
        return default
    try:
        return float(raw.strip())
    except ValueError:
        raise ImproperlyConfigured(f'{key} 必须是数值，实际为 {raw!r}')


def _env_json(key, default):
    raw = os.getenv(key)
    if raw is None or raw.strip() == '':
        return default
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        raise ImproperlyConfigured(f'{key} 必须是合法 JSON，实际为 {raw!r}')


# 系统运行配置
SITE_NAME = 'Lzy高招咨询业务智能平台' # 网站名称

# 允许的域名（纯 env 驱动；开发域写在本地 .env，逗号分隔）
ALLOWED_HOSTS = [h.strip() for h in os.getenv('DJANGO_ALLOWED_HOSTS', '').split(',') if h.strip()]

# CSRF 相关配置（纯 env 驱动；开发域写在本地 .env）
CSRF_TRUSTED_ORIGINS = [o.strip() for o in os.getenv('DJANGO_CSRF_TRUSTED_ORIGINS', '').split(',') if o.strip()]
CSRF_COOKIE_HTTPONLY = False
CSRF_USE_SESSIONS = False

# 跨域请求配置（纯 env 驱动；开发域写在本地 .env）
CORS_ALLOWED_ORIGINS = [o.strip() for o in os.getenv('DJANGO_CORS_ALLOWED_ORIGINS', '').split(',') if o.strip()]

# 如果需要支持凭证（Cookies）
CORS_ALLOW_CREDENTIALS = True


# 数据库配置
# DEPLOY-04：Compose 形态经 env 指服务名（DB_HOST=mysql／REDIS_HOST=redis），默认＝开发本机
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": os.getenv('DB_NAME', 'lzygaokaohelper-v2'),
        "USER": os.getenv('DB_USER', 'lzy20021010'),
        "PASSWORD": os.getenv('DB_PASSWORD', ''),
        "HOST": os.getenv('DB_HOST', 'localhost'),
        "PORT": os.getenv('DB_PORT', '3306'),
    }
}

# 🔴 ENV-T6：测试进程与 runserver 共用 logs/*.log 时，Windows 下 rollover 的动作是
# 「关句柄 → rename」；另一进程持有该句柄时 rename 必抛 PermissionError [WinError 32]，
# 导致轮转静默失败、备份链被空转（一次失败丢一个备份档）、logs 无限增长。
# 判据与 DATA-10 同源：runserver/worker 命令行不含 test ⇒ 对业务零影响。
TESTING = "test" in sys.argv

# 日志配置
# 日志目录（生产经 DJANGO_LOG_DIR 指到仓外绝对路径；默认＝仓内 logs/，开发行为不变）
LOG_DIR = os.getenv('DJANGO_LOG_DIR') or str(BASE_DIR / 'logs')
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
            'filename': os.path.join(LOG_DIR, 'modules.log'),
            'maxBytes': 10 * 1024 * 1024,  # 10MB
            'backupCount': 5,
            'formatter': 'json'
        },
        'ai_model_file': {
            'level': 'INFO',
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': os.path.join(LOG_DIR, 'ai_models.log'),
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
        'ai_analysis.services.QwenAnalyzer': {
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

# 🔴 ENV-T6：测试进程的文件日志改写本进程独立文件（%TEMP%/gkh-test-<pid>-*.log），
# 与 runserver 永不争抢句柄 ⇒ logs/*.log 只剩单进程写、轮转不再失败。
# 日志仍可事后查（文件名带 pid），且不污染仓库。
if TESTING:
    _TEST_LOG_DIR = tempfile.gettempdir()
    LOGGING['handlers']['module_file']['filename'] = os.path.join(
        _TEST_LOG_DIR, 'gkh-test-%d-modules.log' % os.getpid())
    LOGGING['handlers']['ai_model_file']['filename'] = os.path.join(
        _TEST_LOG_DIR, 'gkh-test-%d-ai.log' % os.getpid())

# Redis 缓存配置
# DEPLOY-04：Compose 形态经 env 指服务名（DB_HOST=mysql／REDIS_HOST=redis），默认＝开发本机
REDIS_HOST = os.getenv('REDIS_HOST', '127.0.0.1')
REDIS_PORT = int(os.getenv('REDIS_PORT', '6379'))
REDIS_DB = int(os.getenv('REDIS_DB', '0'))
REDIS_PASSWORD = os.getenv('REDIS_PASSWORD', '')

# 🔴 DATA-10：测试与业务共用 Redis，必须以键前缀硬隔离，否则测试库（空表）会把
# region_map 等缓存写成空值，污染业务环境并挂满 24h TTL。
# 判定对 manage.py test 及其子进程一次到位；runserver/worker 命令行不含 test ⇒ 零影响。
# TESTING 已上移至日志配置之前定义（ENV-T6 复用同一判据，全文件仅一处赋值）。
_CACHE_NS = "lzygaokaohepler_test_" if TESTING else "lzygaokaohepler_"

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
        "KEY_PREFIX": _CACHE_NS,   # DATA-10：测试进程自动切 lzygaokaohepler_test_，业务不受影响
        "VERSION": 1,
        "TIMEOUT": 300,  # 默认 5 分钟过期
    }
}

CACHE_TIMEOUT = {# 各模块缓存配置（可自定义过期时间）
    'default': 300,  # 默认 5 分钟
    'core_data': 3600,  # 核心数据 1 小时
    'workflow': 600,  # 工作流数据 10 分钟
    'ai_analysis': 720,  # AI 分析结果 20 分钟
    'ai_analysis_intermediate': 7200,  # 计算中间态，靠数据版本失效
    'user_role': 1800,  # 用户角色 30 分钟
    'session': 86400 * 7,  # 会话 7 天
}

SESSION_ENGINE = "django.contrib.sessions.backends.cache" # Session 引擎使用 Redis
SESSION_CACHE_ALIAS = "default"
SESSION_COOKIE_AGE = 86400 * 7  # 7 天

# 阿里云百炼配置
ALIYUN_BAILIAN_CONFIG = {
    'API_KEY': os.getenv('ALIYUN_API_KEY', ''),
    'BASE_URL': os.getenv('ALIYUN_BASE_URL'),
    'DEFAULT_MODEL': os.getenv('ALIYUN_DEFAULT_MODEL', 'qwen3.8-flash'),
    'MODELS': {
        'flash': os.getenv('ALIYUN_MODEL_FLASH', 'qwen3.8-flash'),
        'max': os.getenv('ALIYUN_MODEL_MAX', 'qwen3.8-max'),
    },
    'EMBEDDING_MODEL': os.getenv('ALIYUN_EMBEDDING_MODEL', 'qwen3.7-text-embedding'),
    'TIMEOUT': 30,  # API 调用超时时间（秒）
    'MAX_RETRIES': 3,  # 最大重试次数
    'TEMPERATURE': 0.1,  # 生成随机性（0-1，越低越稳定）
    'MAX_TOKENS': 1000,  # 最大生成 token 数
}

PROMPT_VERSION = os.environ.get('PROMPT_VERSION', 'v3')

BATCH_UG_ENABLED = _env_bool('BATCH_UG_ENABLED', False)

# AI 分析配置
AI_ANALYSIS_CONFIG = {
    'enabled': _env_bool('AI_ANALYSIS_ENABLED', True),  # 是否启用 AI 分析
    'primary_strategy': os.getenv('AI_ANALYSIS_PRIMARY_STRATEGY', 'qwen'),  # 主要策略：'qwen'（v2 唯一主策略）
    'fallback_enabled': _env_bool('AI_ANALYSIS_FALLBACK_ENABLED', True),  # 是否启用降级策略
    'fallback_order': _env_json('AI_ANALYSIS_FALLBACK_ORDER', ['qwen', 'rule']),  # 降级顺序（v2：Qwen 主链路，规则引擎保底）

    
    
    # 志愿填报数量上限（按考试类型）：
    # 🔴 调整方法＝只改这里，重启后端即生效；前端「已填 N/上限」由
    #    GET /ai_analysis/api/plan-config/ 读取，不需改前端代码。
    'plan': {
        'volunteer_slots': {'GK': _env_int('AI_ANALYSIS_PLAN_SLOTS_GK', 40), 'VE': _env_int('AI_ANALYSIS_PLAN_SLOTS_VE', 30)},   # GK 普通高考专科批 / VE 高职分类考试
    },

    # 冲稳保定档内核配置（M3-8 / BC-2 / BC-3）：
    # 注意：区间仅为「默认值 + 合法域」，生效值优先级 = 入参 > 已保存配置(本期缺省) > 此处默认；
    # 前端界面注入通道见 GradientCalculator.resolve_params / predict(gradient_params=...)，不得写死。
    'gradient': {
        'method': os.getenv('AI_ANALYSIS_GRADIENT_METHOD', 'score_gap'),            # GK 定档方法（等效分分差）
        'lookback_years': _env_int('AI_ANALYSIS_GRADIENT_LOOKBACK_YEARS', 3),              # 【默认值】回看年数（可被入参覆盖，合法域见 param_limits）
        'gap_aggregate': os.getenv('AI_ANALYSIS_GRADIENT_GAP_AGGREGATE', 'mean'),          # 【默认值】'mean' | 'latest' | 'weighted'
        'active_profile': os.getenv('AI_ANALYSIS_GRADIENT_ACTIVE_PROFILE', 'default'),      # 【默认值】未指定 profile 时使用
        'profiles': {                     # 【默认值集】前端可下发覆盖，无需改代码
            # Δ = 考生等效分 − 院校录取最低分（正=考生更高、更稳）
            # ⚠️ PM 建议默认值，待业务校准（TD-G1）；业务调整在前端界面内进行（BC-3）
            'default': {
                'rush':   {'max': _env_int('AI_ANALYSIS_GRADIENT_RUSH_MAX', -5)},                  # Δ < -5  -> 冲刺
                'stable': {'min': _env_int('AI_ANALYSIS_GRADIENT_STABLE_MIN', -5), 'max': _env_int('AI_ANALYSIS_GRADIENT_STABLE_MAX', 5)},        # -5 <= Δ < 5 -> 稳妥
                # 🔴 M4-3-OC-2（2026-10-23 Lzy 决策）：本键已废弃为主判定——保底下界改由 tier_anchor
                #    的**逐考生** `DeltaSafeMin = E − anchor(target_tier)`（实测 65.0 / 69.0）替代；
                #    与 safe.min=5 差一个量级（同一个 Δ=+5 在专科民办池分位＝100%，词 §1.2）。
                #    🔴 两套不得同时生效：仅当 `delta_safe_min is None`（降级 no_eq）时本键才回退参与判定。
                'safe':   {'min': _env_int('AI_ANALYSIS_GRADIENT_SAFE_MIN', 5)},                   # Δ >= 5 -> 保底（降级态才用；主判定见 tier_anchor）
            },
        },
        'param_limits': {                 # 【合法域】仅用于校验，不是取值
            'gap_abs_max': 200,
            'lookback_years': {'min': 1, 'max': 6},
            'gap_aggregate': ['mean', 'latest', 'weighted'],
        },
        # 超界仅标注 band_over，不改变归档。🔴 M4-3-OC-2 §4.7：`safe: 30` 绝对线已删——保底下界变成
        #   逐考生 DeltaSafeMin（≈65）后，绝对线会让所有 safe 项无脑告警。保底过深改按相对线
        #   `tier_anchor.safe_over`（Δ > DeltaSafeMin + safe_over 才提示），判定在 PlanGenerator 侧
        #   （内核不知道 DeltaSafeMin）。缺 'safe' 键时内核该分支自然不出告警＝只改告警线，
        #   归档语义（band_over 仅标注）不变。
        'band_soft_bounds': {'rush': _env_int('AI_ANALYSIS_GRADIENT_BAND_SOFT_RUSH', -20)},
        'similar_reference': {'enabled': _env_bool('AI_ANALYSIS_SIMILAR_REF_ENABLED', True), 'same_region_field': 'university.region'},  # D-2 无历史兜底
    },

    # 候选窗口分数带预筛（M4-3-OC-1）
    # Δ = 考生分数 − 院校该专业最接近的最低分（正=考生更高=稳/保；负=考生更低=冲）
    # ⚠️ 与 gradient.gap_ranges 是两回事：gap_ranges 定「档位边界」（±5 分，极窄），
    #    本段定「窗口半径」（±N 分，宽得多）。🔴 不得合并、不得互相取值。
    'candidate_window': {
        'enabled': _env_bool('AI_ANALYSIS_WINDOW_ENABLED', True),
        'mode': os.getenv('AI_ANALYSIS_WINDOW_MODE', 'soft'),                 # soft=带内优先+兜底(≡按|Δ|排序) | hard=只留带内(窗口会变小)
        'band_by_risk': {               # N（分带半径，单位：分）
            # 🔴 TD-G2 待业务校准：band 中仅 balanced(30) 有实测支撑（覆盖率 78.7%，词 §2.4）；
            #    aggressive/conservative 为 PM 建议值，评测 risk 恒 balanced，另两档无数据，
            #    不得声称「按实测最优取值」。
            'aggressive':   _env_int('AI_ANALYSIS_WINDOW_BAND_AGGRESSIVE', 40),         # TD-G2 待业务校准
            'balanced':     _env_int('AI_ANALYSIS_WINDOW_BAND_BALANCED', 30),         # ← 唯一有实测支撑的一档（覆盖率 78.7%）
            'conservative': _env_int('AI_ANALYSIS_WINDOW_BAND_CONSERVATIVE', 25),         # TD-G2 待业务校准
        },
        'default_risk': os.getenv('AI_ANALYSIS_WINDOW_DEFAULT_RISK', 'balanced'),     # 调用点拿不到 risk 时的兜底档
        # M4-3-OC-3（2026-10-23 Lzy 决策 A 方案）：容量给到「事实上的不截断」——
        #   GK 3400 >= 当前最大池 3400（C01）；VE 1300 >= 当前最大池 1246（C07/C08）。
        #   🔴 本值不再受「红线 6：只改「谁进」，不改「进多少」」约束，那条约束已由本次决策解除。
        #   🔴 limit 仍保留：作用是「池子异常膨胀时的兜底闸」，不是限制。
        #   🔴 🔴 GK=3400 无余量（C01 池正好 3400）：将来导入使任例 GK 池 >3400 会重新被截断，
        #      靠验收结构判据「逐例 window_size >= pool_size」在第一次发生时立刻暴露。
        #   🔴 本项必须进缓存键指纹（见 PlanGenerator._candidate_window_signature），否则改配置不生效。
        #   🔴 存量 204 条方案与本值不可比（窗口变了）。
        'limit_by_exam': {'GK': _env_int('AI_ANALYSIS_WINDOW_LIMIT_GK', 3400), 'VE': _env_int('AI_ANALYSIS_WINDOW_LIMIT_VE', 1300)},
    },
    
    # M4-3-OC-2（2026-10-23 Lzy 决策「先按分位定档，再由分位反推 Δ 阈值」）：档位锚点＋配比＋次序
    # 背景：OC-3 把窗口铺到全池后 ceiling=100%，但方案一条没变（diff_items_total=0）、窗内深保候选
    #   353–1308 条而方案内 0 条——根因是 _calculate_gradient_fit 对 safe 位「够保就满分」，
    #   Δ=+6 与 Δ=+178 同为 1.0（VERIFY-52）。本笔治：safe 位平坦 ＋ 阈值量级 ＋ 志愿次序。
    # 🔴 两个「档」不是一回事（词 §2）：gradient＝冲/稳/保（候选相对考生的难度）；
    #   tier＝院校档位（education_level × school_nature，主档 4 组 UG/PU·UG/PR·JC/PU·JC/PR）。
    #   行业类型（铁道/师范/医学…）不参与任何一维——Lzy 14:47 已决不做，院校名子串同样禁止。
    'tier_anchor': {
        'enabled': _env_bool('AI_ANALYSIS_TIER_ENABLED', True),          # 🔴 §8 回退开关：False ⇒ 档位重判/safe fit/配比/序号 四处全退回
        'p_lo': _env_float('AI_ANALYSIS_TIER_P_LO', 0.85),             # 合格档位分位下界（业务表述「85% 把握」）
                                  #   🟡 词 §7.1：0.50–0.95 全域给出完全相同的 target_tier/Δ
                                  #   ⇒ p_lo 不是拟合参数；🔴 禁为凑判据 4/5 去调它
        'd_safe': _env_float('AI_ANALYSIS_TIER_D_SAFE', 50.0),           # safe 位 fit 衰减带宽：fit = max(0, 1 - |Δ - DeltaSafeMin| / d_safe)
        'safe_over': _env_float('AI_ANALYSIS_TIER_SAFE_OVER', 50.0),        # 保底过深的相对告警带宽（Δ > DSM + safe_over 才提示，仅标注不归档）
        'pool_min_n': _env_int('AI_ANALYSIS_TIER_POOL_MIN_N', 30),         # target_tier 样本下限：低于此置 anchor_weak=True（只标记不改计算）
        # 🔴 M4-3-OC-6（Lzy 2026-10-24 裁决）：四层＝冲/稳/保/垫。
        #   GK 40 席 → 10/10/10/10（「稳」由 20 降到 10，新增「垫」10）；
        #   VE 30 席 → 7/8/8/7（30 不整除，Lzy 选定 B：中间两层略多）。
        #   🔴 aggressive/conservative 两套（PM 早期建议值、无业务输入）**已下线删除**，
        #      不得保留空键、不得留注释「待校准」；传非 balanced 的 profile 按 balanced 处理
        #      （映射在 _slot_ratio_counts，见 §2.2）。
        #   🔴 软约束不变：候选不足时该组可以不满，绝不拿别组候选凑数。
        'slot_ratios': _env_json('AI_ANALYSIS_TIER_SLOT_RATIOS', {
            'GK': {                                   # 40 席
                'balanced': {'rush': 10, 'stable': 10, 'safe': 10, 'pillow': 10},
            },
            'VE': {                                   # 30 席
                'balanced': {'rush': 7, 'stable': 8, 'safe': 8, 'pillow': 7},
            },
        }),
    },
    
    # M4-GAP-1（2026-10-23 Lzy 决策）：gap 口径开关
    #   'eq'（默认，上线即用）＝等位分差：考生位次 R →（目标年一分一段表）等效分 E(t) → E(t) − 院校线
    #   'raw'                 ＝退回裸分差：考生分 − 院校线（＝本笔之前的数值）
    # 🔴 开关只允许出现在「取等位分的那一行」：内核 GradientCalculator._eq_for_year 与窗口
    #    PlanGenerator._eq_for_record 共用 gap_mode_flag() 单点判定；排序/聚合/定档一律不感知开关
    #    ——回退必须等于「改一个字符串」（词 §6）。非法值按 'eq' 处理并告警（缺省亦 'eq'）。
    # 🔴 口径段已进候选窗口缓存键指纹：_candidate_window_signature() 尾部 :gapeq / :gapraw。
    # 🔴 历史验收数字（M4-3 与 OC-1/OC-3 的 ceiling 曲线、R5 的 Δ 分布、safe.min=5 判断）
    #    全部基于裸分差 ⇒ 本笔之后不可比，须重跑基线再引用。
    'gap_mode': os.getenv('AI_ANALYSIS_GAP_MODE', 'eq'),

    # 缓存配置
    'cache': {
        'enabled': True,
        'expire_seconds': 720,  # 20 分钟
        'prefix': 'ai_analysis:demand:',
    },
    
    # 性能优化
    'optimization': {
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

# 向量库配置（M2-5：Milvus Lite 嵌入式起步，迁移 Standalone 仅改 MILVUS_URI）
VECTOR_DB_CONFIG = {
    'PROVIDER': 'milvus',
    # Lite：本地 .db 文件（默认）；Standalone：'http://127.0.0.1:19530'（可 env 覆盖）
    'URI': os.getenv('MILVUS_URI', str(BASE_DIR / 'rag_index' / 'milvus_admission.db')),
    'COLLECTION': 'admission_corpus',
    'DIM': 1024,
    'METRIC': 'COSINE',
    'INDEX_TYPE': 'HNSW',  # Lite 支持 FLAT/HNSW；HNSW 失败会自动回退 FLAT（见回执）
    'ID_FIELD': 'admission_data_id',
}
# M2-6：BM25 关键词召回通道配置（常量集中，勿散落）
RAG_BM25_CONFIG = {
    'CORPUS_DIR': BASE_DIR / 'rag_corpus',
    'INDEX_DIR': BASE_DIR / 'rag_index',
    'TOKENIZER': 'jieba-search',   # 固定 = jieba.lcut_for_search（搜索模式，提升召回）
    'K1': 1.5,                     # BM25 词频饱和参数
    'B': 0.75,                     # BM25 长度归一参数
    'TOP_K': 10,                   # 默认召回条数
}
# M2-7：结构化（SQL/ORM）召回通道配置
RAG_SQL_CONFIG = {
    'DEFAULT_LIMIT': 50,      # 默认返回上限
    'MAX_LIMIT': 1000,        # 硬上限（防无界全表返回）
    'CACHE_TTL_KEY': 'rag',   # 复用 CacheManager 的模块键（rag 未显式配置 -> 落 CACHE_TIMEOUT['default']=300s）
}
# M2-8：三路召回融合 + 重排
RAG_HYBRID_CONFIG = {
    'STRATEGY': 'rrf',            # 'rrf' | 'weighted'（默认纯秩融合，免疫量纲差异）
    'RRF_K': 60,                  # RRF 平滑常数（业界默认 60）
    'DEFAULT_TOP_K': 10,
    'MAX_TOP_K': 100,             # 硬上限（有界，防无界返回）
    'CANDIDATE_K': 50,            # 每路单通道候选深度（融合前）
    'MAX_CANDIDATE_K': 200,       # 候选深度硬上限
    'SET_RERANK_MAX_RATIO': 0.5,   # 集合内重排规模上限 = max(FLOOR, round(全库行数 × RATIO))
    'SET_RERANK_MAX_FLOOR': 20000,   # 上述上限的下限（语料尚小时保证够用）
    'STRUCTURED_MODE': 'filter',  # 'filter'(硬约束，经 sql.ids 全集交集) | 'boost'(第三秩列表) | 'none'
    'WEIGHTS': {'dense': 0.6, 'sparse': 0.4},  # 仅 'weighted' 用；结构化不参与打分
}
# M2-9：引用溯源输出
RAG_CITATION_CONFIG = {
    'MAX_RESULTS': 100,          # 溯源输出结果上限（有界，超出截断 + warning）
    'DEGRADED_MESSAGE': '未检索到与该查询匹配的招生数据，请调整检索条件或转由咨询师人工核实（系统不编造来源）。',
    'INCLUDE_RAW': False,        # 默认只给最小引用集；True 时附 raw 原文（DB 回查）
    'INCLUDE_NUMERIC': False,    # True 时附 *_num（口径 = rag.contracts.metadata.to_num）
    'CITATION_TEMPLATE': '{university_name} · {major_name} · {admission_year}年 · {candidate_type_display}（{exam_type_display}）',
}
# M2-10：RAG 检索接口（output_fields 不放配置——须由 CITATION_FIELDS 派生，见 rag/services）
RAG_SEARCH_CONFIG = {
    'DEFAULT_TOP_K': 10,          # 未传 top_k 时的默认（服务层缺省交由 hybrid 层，此值供文档口径）
    'MAX_TOP_K': 100,             # 硬上限（与 RAG_HYBRID_CONFIG['MAX_TOP_K'] 同值，两层一致）
    'INCLUDE_TEXT': True,         # 响应是否附语料 text（默认开；关闭则不含 text 键）
    'CORPUS_DIR': BASE_DIR / 'rag_corpus',
    'INDEX_DIR': BASE_DIR / 'rag_index',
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
DEBUG = os.getenv('DJANGO_DEBUG', 'true').strip().lower() in ('1', 'true', 'yes', 'on')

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
    "ai_analysis",
    "rag",
    "agent",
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
STATIC_ROOT = os.getenv('DJANGO_STATIC_ROOT') or str(BASE_DIR / 'staticfiles')
STATICFILES_DIRS = [
    BASE_DIR / "static",
]

# Django-import-export库配置
IMPORT_EXPORT_USE_TRANSACTIONS = True  # 在数据导入中使用数据库事务，以确保安全
IMPORT_EXPORT_SKIP_ADMIN_CONFIRM = True # 在导入数据的时候，不需要确认过程
IMPORT_EXPORT_IMPORT_IGNORE_BLANK_LINES = True  # 在导入Excel时，忽略空行
IMPORT_EXPORT_FORMATS = [CSV, XLSX] # 允许导入导出的格式

# ============ 导出字体（M4-C2）============
# PDF 中文字体文件路径：留空则按内置候选链自动解析（配置项 > static/fonts/ > 系统字体 > CID）
EXPORT_FONT_PATH = ''
# 候选字体全部不可用时，是否允许回退到 reportlab 内置 CID 字体 STSong-Light
# （该字体不嵌入 PDF，部分阅读器可能缺字；设为 False 则直接抛 ExportFontUnavailable）
EXPORT_FONT_ALLOW_CID_FALLBACK = True
# Excel 导出字体名（openpyxl 仅写入字体名，与生成端操作系统无关）
EXPORT_EXCEL_FONT = '宋体'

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
        'user_role.authentication.BearerTokenAuthentication',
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
        'StudentPlanListView'
    ]
}

# Token过期时间设置（可选）
TOKEN_EXPIRE_TIME = timedelta(days=7)

AGENT_CONFIG = {
    'DEFAULT_MODEL': os.getenv('ALIYUN_AGENT_DEFAULT_MODEL', ALIYUN_BAILIAN_CONFIG['DEFAULT_MODEL']),
    'MAX_STEPS': 8,                       # 单次会话最大步骤
    'MAX_REPLANS': 2,                     # 重规划次数上限（防无限循环）
    'LOCK_TTL': 30,                       # Redis 锁 TTL 秒
    'WPS_DEFAULT_KUID': '0s_3175167079',  # 福建高招研究
    'TOOL_DEFAULT_TOP_K': 20,                # 检索工具默认 top_k（上限由工具层 MAX_TOP_K=50 钳制）
    'FC_MODEL': os.getenv('ALIYUN_AGENT_FC_MODEL', ALIYUN_BAILIAN_CONFIG['DEFAULT_MODEL']),              # Function Calling 档位
    'FC_TOOL_CHOICE': 'auto',              # 'auto' | 'required'（强制必调工具）
}

# 测试配置 - 使用独立测试库（严禁与任何生产库同名）
if 'test' in sys.argv:
    _PROD_DB = DATABASES['default']['NAME']
    _TEST_DB = 'lzygaokaohelper-v2-test'          # 独立命名，永不等同生产库
    assert _TEST_DB != _PROD_DB, (
        f'致命配置：测试库名 {_TEST_DB!r} 与生产库名 {_PROD_DB!r} 相同，'
        f'运行 manage.py test 会 DROP 掉生产库！'
    )
    DATABASES['default'].update({
        'TEST': {
            'NAME': _TEST_DB,
            # 注意：'CREATE_DB' 仅为 Oracle 后端参数，MySQL 下无效，已移除
        }
    })


