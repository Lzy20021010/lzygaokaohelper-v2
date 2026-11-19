from common.utils.CacheManager import CacheManager
from datetime import datetime
from django.conf import settings
from typing import Dict, Optional
from workflow.models import Student, StudentProfile
from .QwenAnalyzer import QwenDemandAnalyzer
from .MajorCatalogIndex import absorb_child_majors
import hashlib
import re
import logging

logger = logging.getLogger(__name__)

class DemandAnalysisDispatcher:
    """
    需求分析混合策略调度器
    
    策略优先级：
    1. Qwen API（主要策略）- 语义理解能力强
    2. Rule Engine（保底策略）- 纯规则匹配，快速可靠
    
    功能：
    - 智能策略选择
    - 自动降级处理
    - 缓存统一管理
    - 性能监控日志
    """
    def __init__(self):
        self.config = settings.AI_ANALYSIS_CONFIG
        self.primary_strategy = self.config.get('primary_strategy', 'qwen')
        self.fallback_enabled = self.config.get('fallback_enabled', True)
        self.fallback_order = self.config.get('fallback_order', ['qwen', 'rule'])
        
        # 初始化分析器（懒加载）
        self._qwen_analyzer = None
        
        # 策略状态标记
        self._qwen_available = True
        
        # 性能监控计数器
        self._perf_stats = {
            'total_requests': 0,
            'cache_hits': 0,
            'cache_misses': 0,
            'qwen_calls': 0,
            'rule_calls': 0,
            'total_duration': 0.0,
        }
    
    @property
    def qwen_analyzer(self):
        if self._qwen_analyzer is None and self._qwen_available:
            try:
                self._qwen_analyzer = QwenDemandAnalyzer()
                logger.info("✓ Qwen分析器初始化成功")
            except Exception as e:
                logger.warning(f"⚠ Qwen分析器初始化失败：{e}")
                self._qwen_available = False
                self._qwen_analyzer = None
        return self._qwen_analyzer
    
    # 获取性能统计数据
    def get_performance_stats(self) -> Dict:
        stats = self._perf_stats.copy()
        if stats['total_requests'] > 0:
            stats['cache_hit_rate'] = stats['cache_hits'] / stats['total_requests']
            stats['avg_duration'] = stats['total_duration'] / stats['total_requests']
        else:
            stats['cache_hit_rate'] = 0.0
            stats['avg_duration'] = 0.0
        return stats
    
    def analyze(self, student_id: int, text: str, admission_year: int = None, batch: str = 'ZK',
                force: bool = False) -> Dict:
        """
        智能分析入口方法
        
        Args:
            student_id: 学生 ID
            text: 原始需求文本
            admission_year: 招生年份（可选）
            force: 主动重跑时跳过结果缓存（默认 False）
            
        Returns:
            结构化的偏好字典
        """
        logger.info(f"\n{'='*60}")
        logger.info(f"开始需求分析 - 学生 ID: {student_id}")
        logger.info(f"文本：{text[:50]}...")
        logger.info(f"招生年份：{admission_year or '自动检测'}")
        logger.info(f"{'='*60}")
        
        start_time = datetime.now()
        self._perf_stats['total_requests'] += 1
        
        # 输入验证
        if not text or not isinstance(text, str):
            raise ValueError("需求文本不能为空")
        
        text = text.strip()
        if len(text) == 0:
            raise ValueError("需求文本不能为空")
        
        if len(text) > 2000:
            raise ValueError("需求文本太长，请控制在 2000 字符以内")
        
        # 先检查缓存（统一缓存键）
        cache_key = self._generate_unified_cache_key(text, admission_year, None, batch, student_id)
        # 主动重跑跳过读缓存；算完仍照常覆盖写，供后续复用。
        cached_result = None if force else CacheManager.get(cache_key)
        
        if cached_result:
            logger.info("✓ 命中缓存")
            self._perf_stats['cache_hits'] += 1
            duration = (datetime.now() - start_time).total_seconds()
            self._perf_stats['total_duration'] += duration
            
            # 记录缓存命中性能
            self._log_performance('CACHE', duration, len(text), cache_hit=True)
            
            logger.info(f"分析完成 - 策略：CACHE, 耗时：{duration:.3f}s")
            logger.info(f"{'='*60}\n")
            
            cached = cached_result['result']
            # 旧缓存可能仍是父子并存的旧结构，返回前统一归一（幂等、不写回缓存）
            return {
                **cached,
                'major_preference': absorb_child_majors(cached.get('major_preference') or []),
            }
        
        self._perf_stats['cache_misses'] += 1
        
        result = None
        used_strategy = None
        
        # 检查是否启用 AI 分析
        if not self.config.get('enabled', True):
            logger.info("⚠ AI 分析功能已禁用，使用规则引擎")
            result = self._analyze_with_rule(text, student_id, admission_year, batch)
            used_strategy = 'rule'
        else:
            # 按优先级尝试各策略
            for strategy in self.fallback_order:
                try:
                    logger.info(f"尝试策略：{strategy.upper()}")
                    
                    if strategy == 'qwen':
                        result = self._try_qwen_analysis(student_id, text, admission_year, batch)
                        if result:
                            self._perf_stats['qwen_calls'] += 1
                    elif strategy == 'rule':
                        result = self._analyze_with_rule(text, student_id, admission_year, batch)
                        if result:
                            self._perf_stats['rule_calls'] += 1
                    
                    if result:
                        used_strategy = strategy
                        logger.info(f"✓ 策略 {strategy.upper()} 执行成功")
                        break
                        
                except Exception as e:
                    logger.warning(f"⚠ 策略 {strategy.upper()} 执行失败：{e}")
                    continue
        
        # 如果所有策略都失败，返回错误
        if not result:
            logger.error("❌ 所有分析策略均失败")
            raise RuntimeError("需求分析失败：所有可用策略都无法完成分析")
        
        # 记录性能指标
        duration = (datetime.now() - start_time).total_seconds()
        self._perf_stats['total_duration'] += duration
        self._log_performance(used_strategy, duration, len(text), cache_hit=False)
        
        # 添加到缓存（统一缓存键）
        cache_timeout = self.config.get('cache', {}).get('expire_seconds', 720)
        CacheManager.set(cache_key, {
            'result': result,
            'strategy': used_strategy,
            'duration': duration
        }, timeout=cache_timeout)
        
        logger.info(f"分析完成 - 策略：{used_strategy.upper()}, 耗时：{duration:.2f}s")
        logger.info(f"{'='*60}\n")
        
        return result
    
    def analyze_batch(self, requests: list) -> list:
        """
        批量处理请求（带并发控制）
        
        Args:
            requests: 请求列表，每个元素为 (student_id, text, admission_year)
            
        Returns:
            结果列表
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed
        
        max_workers = self.config.get('optimization', {}).get('max_concurrent_requests', 5)
        results = []
        
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_request = {
                executor.submit(
                    self.analyze, 
                    student_id, 
                    text, 
                    admission_year
                ): (student_id, text, admission_year)
                for student_id, text, admission_year in requests
            }
            
            for future in as_completed(future_to_request):
                request = future_to_request[future]
                try:
                    result = future.result()
                    results.append({
                        'request': request,
                        'result': result,
                        'success': True
                    })
                except Exception as e:
                    results.append({
                        'request': request,
                        'error': str(e),
                        'success': False
                    })
        
        return results
    
    def _try_qwen_analysis(self, student_id: int, text: str, admission_year: int, batch: str = 'ZK') -> Optional[Dict]:
        # 尝试使用 Qwen API 分析
        if not self.qwen_analyzer:
            raise Exception("Qwen分析器不可用")
        
        # 检查 API Key 是否配置
        if not settings.ALIYUN_BAILIAN_CONFIG.get('API_KEY'):
            raise Exception("未配置阿里云 API Key")
        
        return self.qwen_analyzer.analyze_and_save(student_id, text, admission_year, batch)
    
    def _analyze_with_rule(self, text: str, student_id: int, admission_year: int, batch: str = 'ZK') -> Dict:
        """
        使用纯规则引擎分析（保底策略）
        
        不依赖任何模型，仅使用关键词匹配
        """
        logger.info("使用规则引擎分析")
        
        preferences = {
            'major_preference': self._extract_major_by_rule(text, batch=batch),
            'region_preference': self._extract_region_by_rule(text),
            'dim_pref': {
                'school_nature': self._extract_school_nature_by_rule(text),
                'school_level': self._extract_school_level_by_rule(text),
                'school_category': [],
                'candidate_categories': self._extract_candidate_categories_by_rule(text),
                'tuition_max': self._extract_tuition_max_by_rule(text),
                'career_goal': self._extract_career_by_rule(text),
                'special_req': self._extract_special_by_rule(text),
                'other': self._extract_other_by_rule(text),
            },
            'metadata': {
                'time': datetime.now().isoformat(),
                'model': 'rule-engine',
                'len': len(text),
                'src': 'RULE',
                'admission_year': admission_year or datetime.now().year,
                'map_version': 'unknown',
                'batch': batch,
            },
        }
        
        # 保存到数据库
        # 规则引擎产出同样走一次父子归一（该策略只产 EX，正常为无变化；幂等）
        preferences = {
            **preferences,
            'major_preference': absorb_child_majors(preferences.get('major_preference') or []),
        }

        self._save_to_profile(student_id, text, preferences, admission_year)
        
        return preferences

    # 规则引擎：提取专业偏好
    def _extract_major_by_rule(self, text: str, batch='ZK') -> list:
        from .MajorCatalogIndex import get_major_index, levels_for_batch, resolve_major_name
        idx = get_major_index()
        levels = levels_for_batch(batch)
        out = []
        for kw in ('计算机', '软件', '护理', '临床', '机械', '数控',
                   '电子商务', '学前教育', '会计', '铁道'):
            if kw not in text:
                continue
            for name in idx['by_name']:
                if kw in name:
                    hit = resolve_major_name(name, levels=levels)
                    if hit is None:
                        continue
                    out.append({'name': name, 'cat': hit[0], 'sub': hit[1],
                                'lvl': 'EX', 'pri': len(out) + 1, 'conf': 0.5})
                    break
        return out

    # 规则引擎：提取地域偏好
    def _extract_region_by_rule(self, text: str) -> list:
        provinces = [
            '福建', '浙江', '江苏', '广东', '北京', '上海',
            '山东', '湖南', '湖北', '四川', '陕西'
        ]
        
        regions = []
        priority = 1
        for province in provinces:
            if province in text:
                regions.append({
                    'prv': province,
                    'cty': None,
                    'lvl': 'PV',
                    'pri': priority,
                    'rsn': '用户明确要求'
                })
                priority += 1
        
        return regions[:5]

    # 规则引擎：提取职业目标
    def _extract_career_by_rule(self, text: str) -> list:
        """BE-W17-4：职业目标改多值（Lzy 2026-11-11 21:48 裁定）。
        原实现遇首个命中即 return，单选口径下靠 goal_map 顺序决定胜者；
        改多值后必须收集**全部**命中，否则『考公+考研』只剩一个。"""
        goal_map = {
            '就业': 'EM',
            '考研': 'PG',
            '考公': 'CS',
            '创业': 'EN',
            '留学': 'SA',
            '专升本': 'UB',
        }
        out = []
        for keyword, code in goal_map.items():
            if keyword in text and code not in out:
                out.append(code)
        return out

    def _extract_school_level_by_rule(self, text: str) -> list:
        """办学层次（可多选）：文本明示才取，未提及给空数组。

        🔴 BE-W17-5：禁按批次/分数推断——规则引擎只读文本字面。
        ⚠️ 朴素关键词匹配的两类已知误命中，用剔除短语 + 注释兜住，不追求完备
           （本通道只是兜底，主路径走 LLM）：
           1. 「本科线 / 专科线」是分数线概念，不是院校层次 ⇒ 先剔除再匹配；
           2. 「不想读专科」这类否定句仍会命中 JC —— 与 _extract_special_by_rule 同局限。
        """
        probe = text.replace('本科线', '').replace('专科线', '')
        levels = []
        if '本科' in probe:
            levels.append('UG')
        if '专科' in probe:
            levels.append('JC')
        return levels

    def _extract_school_nature_by_rule(self, text: str) -> list:
        """办学性质（可多选）：文本明示才取，未提及给空数组。

        🔴 PU 归 school_nature（Lzy 11-12 裁定）：「公办/民办」是院校属性，不属 special_req。
        ⚠️ 禁加「高职/本科/专科」——那是 school_level，两者不得互相推导。
        已知局限：「不想去民办」这类否定句仍会命中 PR（与同文件其他规则同局限）。
        """
        natures = []
        if '公办' in text:
            natures.append('PU')
        if '民办' in text:
            natures.append('PR')
        return natures

    # 规则引擎：提取特殊要求
    def _extract_special_by_rule(self, text: str) -> list:
        req_map = {
            '包分配': 'PA',
            '好就业': 'HE',
            '工资高': 'HS',
            '稳定': 'ST',
            '当兵': 'MI',
            '考编': 'LI',
            '体面': 'DC',
        }
        
        requirements = []
        for keyword, code in req_map.items():
            if keyword in text:
                requirements.append(code)
        
        return requirements

    def _extract_other_by_rule(self, text: str) -> list:
        """BE-W17-4：LF/NH 已裁码 ⇒ 定性要求降级为 other 短句（无具体金额/省份时的兜底）"""
        out = []
        for kw in ('学费低', '离家近'):
            if kw in text and kw not in out:
                out.append(kw)
        return out[:5]

    def _extract_candidate_categories_by_rule(self, text: str) -> list:
        cats = []
        for kw, name in (('定向', '定向专业'), ('面向', '定向专业'), ('闽台', '闽台合作'),
                         ('中外合作', '中外合作'), ('公费师范', '公费师范'), ('高本贯通', '高本贯通')):
            if kw in text and name not in cats:
                cats.append(name)
        return cats

    def _extract_tuition_max_by_rule(self, text: str):
        import re
        m = re.search(r'学费[^\d]{0,6}(\d{3,6})', text)
        return int(m.group(1)) if m else None

    # 生成统一的缓存键
    def _generate_unified_cache_key(self, text: str, admission_year: int, strategy: str, batch: str = 'ZK', student_id: int = None) -> str:
        text_hash = hashlib.md5(text.encode('utf-8')).hexdigest()
        year_suffix = f':{admission_year}' if admission_year else ''
        # 🔴 Q-14：analyze() 命中缓存会直接 return cached_result['result']，
        #    而结果含按考生展开的地域与 conflicts ⇒ 键必须含 student_id，否则跨考生串味。
        scope = f'stu{student_id}' if student_id is not None else 'stu_anon'
        # demand 用独立版本域 d{id}，与方案域 s{id} 分开，保持三类结果一一对应。
        rev = CacheManager.get_revision(f'd{student_id}') if student_id is not None else 0
        return CacheManager.get_key('ai_analysis', 'demand',
                                    f'{strategy}:{scope}:r{rev}:{text_hash}{year_suffix}:%s' % batch)

    # 记录性能日志
    def _log_performance(self, strategy: str, duration: float, text_length: int, cache_hit: bool = False):
        slow_threshold = self.config.get('logging', {}).get('slow_threshold', 2.0)
        
        if duration > slow_threshold:
            logger.warning(f"⚠ 慢查询警告 - 策略：{strategy}, 耗时：{duration:.2f}s, 文本长度：{text_length}")
            pass
        else:
            logger.info(f"性能正常 - 策略：{strategy}, 耗时：{duration:.2f}s")
            pass

    # 保存到 StudentProfile
    def _save_to_profile(self, student_id: int, text: str, preferences: Dict, admission_year: int):
        try:
            student = Student.objects.get(pk=student_id)
            
            profile, created = StudentProfile.objects.get_or_create(
                student=student,
                defaults={
                    'raw_demand': text,
                    'preferences': {k: v for k, v in preferences.items() if k != 'dropped'}
                }
            )
            
            if not created:
                profile.raw_demand = text
                profile.preferences = {k: v for k, v in preferences.items() if k != 'dropped'}
                profile.save()
            
            logger.info(f"✓ 已保存到 StudentProfile (ID: {profile.id})")
            
        except Exception as e:
            logger.error(f"保存失败：{e}")
            raise

def analyze_demand(student_id: int, text: str, admission_year: int = None) -> Dict:
    """
    便捷函数：分析考生需求
    
    Usage:
        from ai_analysis.services.DemandAnalysisDispatcher import analyze_demand
        
        result = analyze_demand(1, "想报计算机专业，希望在杭州就业")
    """
    dispatcher = DemandAnalysisDispatcher()
    return dispatcher.analyze(student_id, text, admission_year)
