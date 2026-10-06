from common.utils.CacheManager import CacheManager
from datetime import datetime
from django.conf import settings
from typing import Dict, Optional
from workflow.models import Student, StudentProfile
from .QwenAnalyzer import QwenDemandAnalyzer
from .BERTAnalyzer import BERTDemandAnalyzer
import hashlib
import re
import logging

logger = logging.getLogger(__name__)

class DemandAnalysisDispatcher:
    """
    需求分析混合策略调度器
    
    策略优先级：
    1. Qwen API（主要策略）- 语义理解能力强
    2. BERT 本地模型（降级策略）- 无需网络，数据隐私好
    3. Rule Engine（保底策略）- 纯规则匹配，快速可靠
    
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
        self.fallback_order = self.config.get('fallback_order', ['qwen', 'bert', 'rule'])
        
        # 初始化分析器（懒加载）
        self._qwen_analyzer = None
        self._bert_analyzer = None
        
        # 策略状态标记
        self._qwen_available = True
        self._bert_available = True
        
        # 性能监控计数器
        self._perf_stats = {
            'total_requests': 0,
            'cache_hits': 0,
            'cache_misses': 0,
            'qwen_calls': 0,
            'bert_calls': 0,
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
    
    @property
    def bert_analyzer(self):
        if self._bert_analyzer is None and self._bert_available:
            try:
                self._bert_analyzer = BERTDemandAnalyzer()
                logger.info("✓ BERT分析器初始化成功")
            except Exception as e:
                logger.warning(f"⚠ BERT分析器初始化失败：{e}")
                self._bert_available = False
                self._bert_analyzer = None
        return self._bert_analyzer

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
    
    def analyze(self, student_id: int, text: str, admission_year: int = None) -> Dict:
        """
        智能分析入口方法
        
        Args:
            student_id: 学生 ID
            text: 原始需求文本
            admission_year: 招生年份（可选）
            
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
        cache_key = self._generate_unified_cache_key(text, admission_year, None)
        cached_result = CacheManager.get(cache_key)
        
        if cached_result:
            logger.info("✓ 命中缓存")
            self._perf_stats['cache_hits'] += 1
            duration = (datetime.now() - start_time).total_seconds()
            self._perf_stats['total_duration'] += duration
            
            # 记录缓存命中性能
            self._log_performance('CACHE', duration, len(text), cache_hit=True)
            
            logger.info(f"分析完成 - 策略：CACHE, 耗时：{duration:.3f}s")
            logger.info(f"{'='*60}\n")
            
            return cached_result['result']
        
        self._perf_stats['cache_misses'] += 1
        
        result = None
        used_strategy = None
        
        # 检查是否启用 AI 分析
        if not self.config.get('enabled', True):
            logger.info("⚠ AI 分析功能已禁用，使用规则引擎")
            result = self._analyze_with_rule(text, student_id, admission_year)
            used_strategy = 'rule'
        else:
            # 按优先级尝试各策略
            for strategy in self.fallback_order:
                try:
                    logger.info(f"尝试策略：{strategy.upper()}")
                    
                    if strategy == 'qwen':
                        result = self._try_qwen_analysis(student_id, text, admission_year)
                        if result:
                            self._perf_stats['qwen_calls'] += 1
                    elif strategy == 'bert':
                        result = self._try_bert_analysis(student_id, text, admission_year)
                        if result:
                            self._perf_stats['bert_calls'] += 1
                    elif strategy == 'rule':
                        result = self._analyze_with_rule(text, student_id, admission_year)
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
        cache_timeout = self.config.get('cache', {}).get('expire_seconds', 7200)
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
    
    def _try_qwen_analysis(self, student_id: int, text: str, admission_year: int) -> Optional[Dict]:
        # 尝试使用 Qwen API 分析
        if not self.qwen_analyzer:
            raise Exception("Qwen分析器不可用")
        
        # 检查 API Key 是否配置
        if not settings.ALIYUN_BAILIAN_CONFIG.get('API_KEY'):
            raise Exception("未配置阿里云 API Key")
        
        return self.qwen_analyzer.analyze_and_save(student_id, text, admission_year)
    
    def _try_bert_analysis(self, student_id: int, text: str, admission_year: int) -> Optional[Dict]:
        # 尝试使用 BERT 模型分析
        if not self.bert_analyzer:
            raise Exception("BERT分析器不可用")
        
        return self.bert_analyzer.analyze_and_save(student_id, text, admission_year)
    
    def _analyze_with_rule(self, text: str, student_id: int, admission_year: int) -> Dict:
        """
        使用纯规则引擎分析（保底策略）
        
        不依赖任何模型，仅使用关键词匹配
        """
        logger.info("使用规则引擎分析")
        
        preferences = {
            'major_preference': self._extract_major_by_rule(text),
            'region_preference': self._extract_region_by_rule(text),
            'sch_type': self._extract_school_type_by_rule(text),
            'career_goal': self._extract_career_by_rule(text),
            'score_req': self._extract_score_by_rule(text),
            'special_req': self._extract_special_by_rule(text),
            'risk_tol': self._assess_risk_by_rule(text),
            'exam_category': self._extract_exam_by_rule(text, admission_year),
            'constraint_req': self._extract_constraint_by_rule(text),
            'metadata': {
                'time': datetime.now().isoformat(),
                'model': 'rule-engine',
                'len': len(text),
                'src': 'RULE',
                'admission_year': admission_year or datetime.now().year,
                'map_version': 'unknown'
            }
        }
        
        # 保存到数据库
        self._save_to_profile(student_id, text, preferences, admission_year)
        
        return preferences

    # 规则引擎：提取专业偏好
    def _extract_major_by_rule(self, text: str) -> list:

        major_keywords = {
            '计算机': 'CP',
            '软件': 'CP',
            '医卫': 'YW',
            '医学': 'YW',
            '护理': 'YW',
            '经管': 'JG',
            '财经': 'JG',
            '会计': 'JG',
            '教育': 'JY',
            '师范': 'JY',
            '土建': 'TJ',
            '土木': 'TJ',
            '机械': 'JX',
            '电工': 'DG',
            '电子': 'DZ',
            '美术': 'MS',
            '设计': 'MS',
            '旅游': 'LY',
            '酒店': 'LY',
        }
        
        majors = []
        priority = 1
        for keyword, category in major_keywords.items():
            if keyword in text:
                majors.append({
                    'name': f'{keyword}相关专业',
                    'cat': category,
                    'lvl': 'KY',
                    'pri': priority,
                    'conf': 0.5
                })
                priority += 1
        
        return majors[:5]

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
                    'lvl': 'PR',
                    'pri': priority,
                    'rsn': '用户明确要求'
                })
                priority += 1
        
        return regions[:5]

    # 规则引擎：提取学校类型
    def _extract_school_type_by_rule(self, text: str) -> Optional[str]:
        type_map = {
            '本科': 'UG',
            '专科': 'JC',
            '高职': 'JC',
            '985': '98',
            '211': '21',
            '公办': 'GA',
            '民办': 'PR',
        }
        
        for keyword, code in type_map.items():
            if keyword in text:
                return code
        
        return None

    # 规则引擎：提取职业目标
    def _extract_career_by_rule(self, text: str) -> Optional[str]:
        goal_map = {
            '就业': 'EM',
            '考研': 'PG',
            '考公': 'CS',
            '创业': 'EN',
            '留学': 'SA',
            '专升本': 'UB',
        }
        
        for keyword, code in goal_map.items():
            if keyword in text:
                return code
        
        return None

    # 规则引擎：提取分数要求
    def _extract_score_by_rule(self, text: str) -> Optional[Dict]:
        score_info = {}
        
        # 匹配分数
        score_pattern = r'(\d{2,3})\s*分'
        score_matches = re.findall(score_pattern, text)
        if score_matches:
            score_info['exp_score'] = int(score_matches[0])
        
        # 匹配位次
        rank_pattern = r'(\d{4,6})\s*名'
        rank_matches = re.findall(rank_pattern, text)
        if rank_matches:
            score_info['exp_rank'] = int(rank_matches[0])
        
        return score_info if score_info else None

    # 规则引擎：提取特殊要求
    def _extract_special_by_rule(self, text: str) -> list:
        req_map = {
            '包分配': 'PA',
            '好就业': 'HE',
            '工资高': 'HS',
            '稳定': 'ST',
            '当兵': 'MI',
            '考编': 'LI',
            '学费低': 'LF',
            '离家近': 'NH',
        }
        
        requirements = []
        for keyword, code in req_map.items():
            if keyword in text:
                requirements.append(code)
        
        return requirements

    # 规则引擎：评估风险承受能力
    def _assess_risk_by_rule(self, text: str) -> str:
        aggressive_keywords = ['冲刺', '冒险', '搏一搏', '冲一冲']
        conservative_keywords = ['保底', '稳妥', '稳一点', '保险']
        
        ag_count = sum(1 for kw in aggressive_keywords if kw in text)
        co_count = sum(1 for kw in conservative_keywords if kw in text)
        
        if ag_count > co_count:
            return 'AG'
        elif co_count > ag_count:
            return 'CO'
        else:
            return 'BA'

    # 规则引擎：提取考试类别
    def _extract_exam_by_rule(self, text: str, admission_year: int) -> Optional[Dict]:
        exam_type = 'GK'
        if any(kw in text for kw in ['高职分类', '分类考试', '单招']):
            exam_type = 'VE'
        
        category = None
        if '物理' in text and ('组' in text or '类' in text):
            category = 'WL'
        elif '历史' in text and ('组' in text or '类' in text):
            category = 'LS'
        
        if category:
            return {
                'type': exam_type,
                'category': category,
                'lvl': 'EX',
                'conf': 0.9,
                'admission_year': admission_year or datetime.now().year,
                'map_version': 'before_2027' if (admission_year or datetime.now().year) <= 2026 else 'after_2027'
            }
        
        return None

    # 规则引擎：提取约束条件
    def _extract_constraint_by_rule(self, text: str) -> Dict:
        constraint = {
            'tuition_pref': 'NA',
            'tuition_max': None,
            'target_region_only': False
        }
        
        if any(kw in text for kw in ['学费低', '便宜']):
            constraint['tuition_pref'] = 'LF'
        elif any(kw in text for kw in ['不在乎学费', '无所谓']):
            constraint['tuition_pref'] = 'HT'
        
        if any(kw in text for kw in ['定向', '面向']):
            constraint['target_region_only'] = True
        
        return constraint

    # 生成统一的缓存键
    def _generate_unified_cache_key(self, text: str, admission_year: int, strategy: str) -> str:
        text_hash = hashlib.md5(text.encode('utf-8')).hexdigest()
        year_suffix = f':{admission_year}' if admission_year else ''
        return CacheManager.get_key('ai_analysis', 'demand', f'{strategy}:{text_hash}{year_suffix}')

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
                    'preferences': preferences
                }
            )
            
            if not created:
                profile.raw_demand = text
                profile.preferences = preferences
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
