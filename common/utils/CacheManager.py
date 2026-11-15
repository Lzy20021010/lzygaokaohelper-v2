from django.core.cache import cache
from django.conf import settings
from typing import Dict
import logging

logger = logging.getLogger(__name__)

class CacheManager:
    """
    统一的缓存管理器

    提供以下功能：
    1. 统一的键名管理
    2. 自动序列化和反序列化
    3. 缓存预热和刷新
    4. 缓存统计和监控
    """

    # 缓存键前缀定义
    KEY_PREFIX = 'cache:'

    @classmethod
    def get_key(cls, module: str, type: str, identifier: str = None) -> str:
        """
        生成缓存键
        
        Args:
            module: 模块名（如 core_data, workflow）
            type: 类型（如 major, university, student）
            identifier: 标识符（如 ID、哈希值等）
            
        Returns:
            完整的缓存键字符串
        """
        key = f"{cls.KEY_PREFIX}{module}:{type}"
        if identifier:
            key += f":{identifier}"
        return key
    
    @classmethod
    def get_redis_stats(cls) -> Dict:
        """
        获取 Redis 缓存统计信息
        
        Returns:
            包含 Redis 状态的字典
        """
        try:
            from django.core.cache import cache
            
            # 获取 Redis 客户端
            redis_client = cache.client.get_client()
            
            # 获取 Redis 信息
            info = redis_client.info()
            
            # 获取数据库信息（db0）
            db_stats = {}
            for key, value in info.items():
                if isinstance(key, str) and key.startswith('db'):
                    db_stats[key] = value
            
            return {
                'connected': True,
                'used_memory_human': info.get('used_memory_human', 'N/A'),
                'used_memory_peak_human': info.get('used_memory_peak_human', 'N/A'),
                'total_connections_received': info.get('total_connections_received', 0),
                'keyspace_hits': info.get('keyspace_hits', 0),
                'keyspace_misses': info.get('keyspace_misses', 0),
                **db_stats
            }
        except Exception as e:
            return {
                'connected': False,
                'error': str(e)
            }

    @classmethod
    def get(cls, key: str, default=None):
        """
        从缓存获取数据

        Args:
            key: 缓存键
            default: 默认值

        Returns:
            缓存的数据或默认值
        """
        try:
            value = cache.get(key, default)
            logger.debug(f"✓ 缓存命中：{key}")
            return value
        except Exception as e:
            logger.error(f"✗ 缓存读取失败 {key}: {e}")
            return default

    @classmethod
    def set(cls, key: str, value, timeout: int = None):
        """
        设置缓存

        Args:
            key: 缓存键
            value: 缓存值（自动序列化）
            timeout: 过期时间（秒），None 使用模块默认值
        """
        try:
            if timeout is None:
                timeout = cls._get_default_timeout(key)

            cache.set(key, value, timeout=timeout)
            logger.debug(f"✓ 缓存已设置：{key} (TTL: {timeout}s)")
        except Exception as e:
            logger.error(f"✗ 缓存写入失败 {key}: {e}")

    # 删除缓存
    @classmethod
    def delete(cls, key: str):
        try:
            cache.delete(key)
            logger.debug(f"✓ 缓存已删除：{key}")
        except Exception as e:
            logger.error(f"✗ 缓存删除失败 {key}: {e}")

    # CACHE-INV-1：短别名 → 模块名（历史调用点沿用 wf:/cd:/ur:/ai:，键空间用的是模块全名）
    MODULE_ALIAS = {'wf:': 'workflow:', 'cd:': 'core_data:',
                    'ur:': 'user_role:', 'ai:': 'ai_analysis:'}

    @classmethod
    def _normalize_pattern(cls, pattern: str) -> str:
        """把历史短别名归一为 get_key() 的键空间；已是全名则原样返回。"""
        if pattern.startswith(cls.KEY_PREFIX):
            return pattern
        for short, full in cls.MODULE_ALIAS.items():
            if pattern.startswith(short):
                return cls.KEY_PREFIX + full + pattern[len(short):]
        return cls.KEY_PREFIX + pattern      # 兜底：补 cache: 前缀

    @classmethod
    def delete_pattern(cls, pattern: str):
        """
        批量删除匹配模式的缓存（CACHE-INV-1 修复：短别名归一 + django_redis 内建 delete_pattern）

        Args:
            pattern: 匹配模式，如 "cd:university:*"（历史短别名）或 "cache:core_data:university:*"（全名）
        """
        try:
            normalized = cls._normalize_pattern(pattern)
            # 🔴 交给 django_redis 内建 delete_pattern：服务端 SCAN（itersize），并自动补
            #    KEY_PREFIX=lzygaokaohepler_ + VERSION=1（与 make_key 同一套键空间）。
            #    旧实现 client.keys("cd:...:*") 与真实键空间错位 ⇒ 恒 0 命中（存量缺陷）。
            cache.delete_pattern(normalized)
            logger.info(f"✓ 批量删除缓存：{pattern} → {normalized}")
        except Exception as e:
            logger.error(f"✗ 批量删除失败 {pattern}: {e}")

    # 检查缓存是否存在
    @classmethod
    def exists(cls, key: str) -> bool:
        try:
            return cache.has_key(key)
        except Exception:
            return False

    @classmethod
    def clear_module(cls, module: str):
        """
        清空整个模块的缓存

        Args:
            module: 模块名（core_data / workflow / ai_analysis / user_role）

        Note:
            CACHE-INV-1-OC-1：原实现引用从未定义的 cls.KEY_PREFIXES ⇒ 必抛 AttributeError。
            改走 delete_pattern(f"{module}:*") —— 走 _normalize_pattern 兜底分支补 'cache:' 前缀，
            与 get_key() 产出的键空间天然同源，**不再维护第二份「模块→pattern」字典**
            （两份字典不同步就是下一个事故源）。
            🔴 结尾的 `*` 不能省：不带通配的 'cache:workflow:' 只会去匹配同名精确键 ⇒ 删不到东西。
        """
        cls.delete_pattern(f"{module}:*")
        logger.info(f"✓ 已清空模块 {module} 的缓存")


    # AI 结果类缓存按变化来源分别失效；按保存动作触发，不做内容 diff。
    # 目录索引 / 地域映射属 core_data 键空间，按 7200s 自然过期，不随单考生需求变化重建。
    # AI 结果类缓存按变化来源分别失效；按保存动作触发，不做内容 diff。
    # 目录索引 / 地域映射属 core_data 键空间，按 7200s 自然过期，不随单考生需求变化重建。
    # 键名带明文考生 / 方案段以便定向失效；带 r{rev} 段以便保存动作直接换键。
    PLAN_RESULT_PREFIX = 'cache:ai_analysis:plan:gen'
    DEMAND_RESULT_PREFIX = 'cache:ai_analysis:demand'
    REPORT_RESULT_PREFIX = 'cache:ai_analysis:report:gen'
    # 版本号只增不删、永久保留；设短 TTL 会让 rev 回退、旧键复活。
    REV_KEY_TMPL = 'cache:ai_analysis:meta:rev:{scope}'
    # 录取数据版本号：导入成功 +1，全部中间态键立即 miss（无需扫描 / 删键）。
    DATA_REV_KEY = 'cache:ai_analysis:meta:data_rev'

    @classmethod
    def _rev_key(cls, scope):
        return cls.REV_KEY_TMPL.format(scope=scope)

    @classmethod
    def get_revision(cls, scope):
        """读缓存版本号；键不存在视为 0（不写入 Redis，避免首存产生无意义键）。"""
        from django.core.cache import cache
        return int(cache.get(cls._rev_key(scope)) or 0)

    @classmethod
    def bump_revision(cls, scope, reason: str = ''):
        """保存动作触发：版本 +1，该 scope 的旧键因键名变化自动 miss。"""
        from django.core.cache import cache
        key = cls._rev_key(scope)
        if cache.get(key) is None:
            rev = 1
            cache.set(key, rev, timeout=None)
        else:
            rev = cache.incr(key)
        logger.info("✓ 缓存版本号已递增：scope=%s rev=%s reason=%s" % (scope, rev, reason))
        return rev

    @classmethod
    def get_data_revision(cls):
        """全局数据版本号；键不存在视为 0。"""
        from django.core.cache import cache
        return int(cache.get(cls.DATA_REV_KEY) or 0)

    @classmethod
    def bump_data_revision(cls, reason=""):
        """录取数据导入完成后 +1；全部中间态键立即 miss，无 SCAN / 无删键。"""
        from django.core.cache import cache
        if cache.get(cls.DATA_REV_KEY) is None:
            rev = 1
            cache.set(cls.DATA_REV_KEY, rev, timeout=None)
        else:
            rev = cache.incr(cls.DATA_REV_KEY)
        logger.info("✓ 数据版本号已递增：rev=%s reason=%s" % (rev, reason))
        return rev

    @classmethod
    def invalidate_plan_cache(cls, student_id, reason: str = ''):
        """需求内容变化（重新分析 / 手动保存）后，该考生的一键填报结果立即失效。"""
        rev = cls.bump_revision('s%s' % student_id, reason)
        cls.delete_pattern('%s:s%s:*' % (cls.PLAN_RESULT_PREFIX, student_id))
        logger.info("✓ 一键填报结果缓存已失效：student=%s rev=%s reason=%s"
                    % (student_id, rev, reason))

    @classmethod
    def invalidate_demand_cache(cls, student_id, reason: str = ''):
        """原始需求文本保存后，该考生的需求分析结果立即失效（含同值重存）。"""
        rev = cls.bump_revision('d%s' % student_id, reason)
        cls.delete_pattern('%s:*:stu%s:*' % (cls.DEMAND_RESULT_PREFIX, student_id))
        logger.info("✓ 需求分析结果缓存已失效：student=%s rev=%s reason=%s"
                    % (student_id, rev, reason))

    @classmethod
    def invalidate_report_cache(cls, plan_id, reason: str = ''):
        """志愿表内容变化后，该方案的报告结果立即失效（含同值重存）。"""
        rev = cls.bump_revision('p%s' % plan_id, reason)
        cls.delete_pattern('%s:p%s:*' % (cls.REPORT_RESULT_PREFIX, plan_id))
        logger.info("✓ 报告结果缓存已失效：plan=%s rev=%s reason=%s"
                    % (plan_id, rev, reason))
    # 根据键名推断默认的过期时间（使用 settings 配置）
    @classmethod
    def _get_default_timeout(cls, key: str) -> int:
        # CACHE-INV-1 同批小疵：历史只判短别名（'wf:' 等），对 get_key() 产出的全名键恒不命中；
        # 归一后判全名（短别名经 _normalize_pattern 兼容旧形态，既有行为不变）。
        k = cls._normalize_pattern(key)
        # 🔴 中间态必须排在 'cache:ai_analysis:' 兜底之前，否则会被 720 吃掉
        if 'cache:ai_analysis:plan:ref:' in k or 'cache:ai_analysis:tier_anchor:' in k:
            return settings.CACHE_TIMEOUT.get('ai_analysis_intermediate', 7200)
        if 'cache:ai_analysis:' in k:
            return settings.CACHE_TIMEOUT.get('ai_analysis', 720)
        elif 'cache:core_data:' in k:
            return settings.CACHE_TIMEOUT.get('core_data', 3600)
        elif 'cache:workflow:' in k:
            return settings.CACHE_TIMEOUT.get('workflow', 600)
        elif 'cache:user_role:' in k:
            return settings.CACHE_TIMEOUT.get('user_role', 1800)
        else:
            return settings.CACHE_TIMEOUT.get('default', 300)
    
    @classmethod
    def get_module_timeout(cls, module: str) -> int:
        """
        获取指定模块的默认缓存超时时间
        
        Args:
            module: 模块名
            
        Returns:
            缓存超时时间（秒）
        """
        timeout_map = {
            'core_data': settings.CACHE_TIMEOUT.get('core_data', 3600),
            'workflow': settings.CACHE_TIMEOUT.get('workflow', 600),
            'ai_analysis': settings.CACHE_TIMEOUT.get('ai_analysis', 720),
            'user_role': settings.CACHE_TIMEOUT.get('user_role', 1800),
        }
        return timeout_map.get(module, settings.CACHE_TIMEOUT.get('default', 300))

    # 获取缓存统计信息
    @classmethod
    def get_stats(cls) -> dict:
        try:
            client = cache.client.get_client()
            info = client.info('stats')
            return {
                'keyspace_hits': info.get('keyspace_hits', 0),
                'keyspace_misses': info.get('keyspace_misses', 0),
                'hit_rate': cls._calculate_hit_rate(info),
            }
        except Exception as e:
            logger.error(f"获取缓存统计失败：{e}")
            return {}

    # 计算缓存命中率
    @classmethod
    def _calculate_hit_rate(cls, info: dict) -> float:
        hits = info.get('keyspace_hits', 0)
        misses = info.get('keyspace_misses', 0)
        total = hits + misses
        return round(hits / total * 100, 2) if total > 0 else 0.0

def cache_result(key_pattern: str, timeout: int = None):
    """
    装饰器：自动缓存函数返回值

    用法：
    @cache_result(key_pattern="cd:university:{university_id}", timeout=3600)
    def get_university_data(university_id):
        ...

    Args:
        key_pattern: 键名模板，支持格式化参数
        timeout: 过期时间（秒）
    """

    def decorator(func):
        from functools import wraps

        @wraps(func)
        def wrapper(*args, **kwargs):
            # 尝试从参数中提取键值
            import inspect
            sig = inspect.signature(func)
            bound_args = sig.bind(*args, **kwargs)
            bound_args.apply_defaults()

            # 生成缓存键
            try:
                cache_key = key_pattern.format(**bound_args.arguments)
            except KeyError:
                cache_key = f"tmp:{func.__name__}:{hash(str(args) + str(kwargs))}"

            # 尝试从缓存获取
            cached_value = CacheManager.get(cache_key)
            if cached_value is not None:
                return cached_value

            # 执行函数并缓存结果
            result = func(*args, **kwargs)
            CacheManager.set(cache_key, result, timeout=timeout)

            return result

        return wrapper

    return decorator