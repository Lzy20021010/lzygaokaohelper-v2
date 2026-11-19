from common.utils.CacheManager import CacheManager
from common.province import province_label
from dashscope import MultiModalConversation
from .dashscope_setup import setup_dashscope
from .llm_usage import extract_usage, record   # M4-5：用量观测唯一收口（旁路，绝不影响业务）
from .MajorCatalogIndex import absorb_child_majors, get_major_index, levels_for_batch, resolve_major_name
from ..prompts import render   # M4-4：prompt 注册表唯一读取口
setup_dashscope()  # M2-4：统一设置专属域名 base_http_api_url
from datetime import datetime
from django.conf import settings
from typing import Dict, Optional
from core_data.models import University
from workflow.models import Student, StudentProfile
import numpy as np
import json
import hashlib
import re
import logging

logger = logging.getLogger(__name__)

# 🔴 DATA-9（L2'）：行政后缀白名单——闭集归一专用，严禁开放域模糊匹配
_ADMIN_SUFFIXES = ('特别行政区', '自治区', '自治州', '省', '市')


def _strip_admin_suffix(name: str) -> str:
    """剥离行政后缀。纯函数、幂等；剥完为空则原样返回。"""
    n = (name or '').strip()
    for s in _ADMIN_SUFFIXES:
        if n.endswith(s) and len(n) > len(s):
            return n[: -len(s)]
    return n


# Q-11：相对地域词——必须由后端解析，提示词写不出来（'prv' 要求具体省份，模型只能猜或照抄原文）
# 🔴 只做「整串精确匹配」，禁开放模糊匹配；更禁改 _normalize_region_name 的前缀逻辑（P6 守着）
_REL_IN = {'省内', '本省', '本地'}
_REL_OUT = {'省外', '外省', '外地'}
_REL_ANY = {'省内外', '省内省外', '哪都行', '全国', '不限地域'}
_REGION_NOISE_SUFFIXES = ('院校', '的', '地区', '学校')


def _strip_region_noise(n: str) -> set:
    """生成候选集：原串 ＋ 去掉修饰后缀的串（'省内院校'→'省内'、'省外的'→'省外'）"""
    cands = {n}
    for suf in _REGION_NOISE_SUFFIXES:
        if n.endswith(suf) and len(n) > len(suf):
            cands.add(n[: -len(suf)])
    return cands


def _resolve_relative_region(raw, exam_province, provinces):
    """相对语义解析。返回 (kind, payload)；非相对词/缺本省时返回 (None, None)。

    kind: 'IN'  -> payload = exam_province
          'OUT' -> payload = [除 exam_province 外的全部省份]
          'ANY' -> payload = 全部省份
    🔴 取不到 exam_province 时返回 (None, None)，由调用方按「未解析」处理并留痕（Lzy 已否决默认值）。
    """
    if not raw or not raw.strip():
        return None, None
    # 🔴 库内省份存代码（FJ/JS），院校地区闭集是中文 ⇒ 在此**单点**转中文。
    #    不认中文入参（不做映射）：传中文得到空串，走下面「缺本省」分支留痕。
    exam_province = province_label(exam_province)
    n = raw.strip()
    cands = _strip_region_noise(n)
    # 'ANY' 必须先判：'省内省外都可以' 同时含'省内'与'省外'
    if any(x in n for x in _REL_ANY) or ('省内' in n and '省外' in n):
        return 'ANY', list(provinces)
    if cands & _REL_IN:
        return ('IN', exam_province) if exam_province else (None, None)
    if cands & _REL_OUT:
        if not exam_province:
            return None, None
        return 'OUT', [p for p in provinces if p != exam_province]
    return None, None


class QwenDemandAnalyzer:
    def __init__(self):
        self.api_key = settings.ALIYUN_BAILIAN_CONFIG.get('API_KEY')
        self.model = settings.ALIYUN_BAILIAN_CONFIG.get('DEFAULT_MODEL', 'qwen3.8-flash')
        self.timeout = settings.ALIYUN_BAILIAN_CONFIG.get('TIMEOUT', 10)
        self.max_retries = settings.ALIYUN_BAILIAN_CONFIG.get('MAX_RETRIES', 2)

        logger.info("QwenDemandAnalyzer 初始化完成", extra={
            'model': self.model,
            'max_retries': self.max_retries,
            'has_api_key': bool(self.api_key)
        })

        self._load_real_data()
        self.major_index = get_major_index()

    # 加载真实的专业和院校数据
    def _load_real_data(self):
        logger.info("开始加载真实数据到分析器")

        # 专业分类映射已移除（BE-W16-2）：由 `MajorCatalogIndex.get_major_index()` 统一提供，见 __init__。

        cache_key = CacheManager.get_key('core_data', 'university', 'region_map')
        self.region_map = CacheManager.get(cache_key)

        # 🔴 DATA-10 B：判空下沉到真正可被污染的子字段（VERIFY-26）——
        # 原式 `if not self.region_map` 对「空列表＋非空嵌套字典」为假，坏值将沿用满 24h TTL
        _bad = (
            not self.region_map
            or not self.region_map.get('provinces')
            or not self.region_map.get('cities')
        )
        if _bad:
            logger.debug("地域信息映射未命中缓存或子字段为空，正在从数据库加载")
            self.region_map = {
                # 🔴 DATA-9 L1：显式 order_by(字段) 破除 Meta.ordering 对 DISTINCT 的拖拽（school_code 混入 SELECT 列），
                # 实测 SQL=SELECT DISTINCT region ... ORDER BY 1 ASC：DISTINCT 生效且结果确定有序（消 M4-4-OC-2 漂移根因）
                'provinces': list(University.objects.order_by('region').values_list('region', flat=True).distinct()),
                'cities': list(University.objects.order_by('city').values_list('city', flat=True).distinct()),
                'region_types': dict(University.REGION_TYPE_CHOICES),
                'city_types': dict(University.CITY_TYPE_CHOICES),
            }
            # 🔴 DATA-10 B：空结果不入缓存——即使隔离被绕过（如脚本误连业务库），下一次请求即重建，
            # 不再把空值固化 24h；空域必须显式报错（禁降级为 WARNING，禁加候选为空跳过校验）
            if self.region_map.get('provinces') and self.region_map.get('cities'):
                CacheManager.set(cache_key, self.region_map, timeout=7200)
                logger.info("地域信息映射已重新加载并缓存", extra={'province_count': len(self.region_map['provinces'])})
            else:
                logger.error("地域映射为空，拒绝写入缓存", extra={
                    'province_count': len(self.region_map.get('provinces') or []),
                    'city_count': len(self.region_map.get('cities') or []),
                })

        # 加载考生类别示例（分 2027 年前后两个版本）
        self._load_candidate_type_examples()
        logger.info("真实数据加载完成", extra={
            'provinces_loaded': len(self.region_map['provinces'])
        })

        # DATA-9（L2'）：归一化索引——不进 region_map、不进缓存（缓存结构保持不变 ⇒ 旧缓存可直接复用）
        # 实测 31 省 / 342 城归一化键冲突 0 个（见 probe_norm_algo.log §D）
        self._prov_norm = {_strip_admin_suffix(v): v for v in self.region_map['provinces']}
        self._city_norm = {_strip_admin_suffix(v): v for v in self.region_map['cities']}

    # 加载考生类别示例（分版本）
    def _load_candidate_type_examples(self):
        # 2027 年及之前使用的类别（旧版 - 28 类）
        self.candidate_type_examples_before_2027 = {
            'GK': {'WL': '物理组', 'LS': '历史组'},
            'VE': {
                'CP': '计算机类', 'YW': '医药卫生类', 'JG': '经管类',
                'JY': '教育类', 'TJ': '土建类', 'JX': '机械类',
                'DG': '电工类', 'DZ': '电子类', 'MS': '美术与设计类',
                'NL': '农林类', 'XM': '畜牧类', 'FY': '渔业类',
                'TM': '土木工程类', 'ZZ': '制造类', 'HG': '化工类',
                'MZ': '纺织类', 'FZ': '服装类', 'SP': '食品类',
                'QC': '汽车类', 'GD': '城市轨道交通类', 'TD': '铁道运输类',
                'HY': '航运技术管理类', 'XS': '形象设计类', 'CJ': '财经管理类',
                'SM': '商贸管理类', 'WG': '物流管理类', 'LY': '旅游服务类',
                'CY': '餐饮类', 'YY': '音乐与表演类', 'GB': '广播影视类',
                'TY': '体育类', 'BG': '办公事务类', 'GG': '公共管理与服务类',
                'GS': '面向高中生类'
            }
        }
        
        # 2027 年之后使用的类别（新版 - 13 类）
        self.candidate_type_examples_after_2027 = {
            'GK': {'WL': '物理组', 'LS': '历史组'},
            'VE': {
                'GS': '面向高中生类', 'SW': '生物类', 'TJ': '土建类',
                'HX': '化学类', 'JX': '机械类', 'DG': '电工类',
                'MS': '美术类', 'XX': '信息类', 'YW': '医卫类',
                'JG': '经管类', 'JY': '教育类', 'LY': '旅游类',
                'BY': '表演类'
            }
        }
        
        # 默认使用新版（会在分析时根据年份调整）
        self.candidate_type_examples = self.candidate_type_examples_after_2027

    def _get_candidate_type_examples_for_year(self, admission_year: int) -> Dict:
        """
        根据招生年份返回对应的考生类别示例
        
        Args:
            admission_year: 招生年份
            
        Returns:
            对应的类别示例字典
        """
        logger.debug("获取考生类别示例", extra={'admission_year': admission_year})

        if admission_year <= 2026:
            example_count = len(self.candidate_type_examples_before_2027.get('VE', {}))
            logger.info("使用旧版考生类别体系", extra={
                'version': 'before_2027',
                've_category_count': example_count
            })
            return self.candidate_type_examples_before_2027
        else:
            example_count = len(self.candidate_type_examples_after_2027.get('VE', {}))
            logger.info("使用新版考生类别体系", extra={
                'version': 'after_2027',
                've_category_count': example_count
            })
            return self.candidate_type_examples_after_2027

    # 从文本中提取招生年份
    def _extract_admission_year_from_text(self, text: str) -> Optional[int]:
        """
        从原始需求文本中提取招生年份
        
        Args:
            text: 原始需求文本
            
        Returns:
            提取到的年份，未找到则返回 None
        """
        logger.debug("尝试从文本中提取招生年份", extra={'text_length': len(text), 'text_preview': text[:50]})

        # 匹配类似"2025 年"、"2026 级"等
        year_pattern = r'(202\d|203\d)\s*(?:年 | 级)'
        match = re.search(year_pattern, text)
        if match:
            year = int(match.group(1))
            logger.info("成功从文本中提取招生年份", extra={'extracted_year': year})
            return year
        else:
            logger.info("未能从文本中提取到招生年份")
            return None

    def analyze_and_save(self, student_id: int, text: str, admission_year: int = None,
                         batch: str = 'ZK') -> Dict:
        """
        分析需求并保存到 StudentProfile
        
        Args:
            student_id: 学生 ID
            text: 原始需求文本
            admission_year: 招生年份（可选，如果不提供则尝试从文本中提取或默认为当前年份）
        """
        logger.info("开始 Qwen 需求分析流程", extra={
            'student_id': student_id,
            'text_length': len(text),
            'text_preview': text[:50],
            'provided_admission_year': admission_year
        })

        # 如果未提供招生年份，尝试从文本中提取或使用当前年份
        if admission_year is None:
            admission_year = self._extract_admission_year_from_text(text)
            if admission_year is None:
                admission_year = datetime.now().year
                logger.info("未指定且未提取到招生年份，使用当前年份", extra={'current_year': admission_year})
            else:
                logger.info("从文本中成功提取招生年份", extra={'extracted_year': admission_year})
        else:
            logger.info("使用调用方指定的招生年份", extra={'admission_year': admission_year})

        cache_key = self._generate_cache_key(text, admission_year, batch, student_id)
        logger.debug("生成缓存键", extra={'cache_key': cache_key})

        cached_result = CacheManager.get(cache_key)
        if cached_result:
            logger.info("缓存命中，使用缓存结果", extra={'cache_key': cache_key})
            preferences = cached_result
        else:
            logger.info("缓存未命中，调用 Qwen API", extra={
                'model': self.model,
                'admission_year': admission_year
            })

            try:
                preferences = self._call_qwen_api(text, admission_year, batch, student_id)
                prob_mean = np.mean([p['conf'] for p in preferences.get('major_preference', [])]) if preferences.get('major_preference') else 0.0
                logger.info("Qwen API 调用成功", extra={
                    'confidence_mean': prob_mean,
                    'preference_count': len(preferences.get('major_preference', [])),
                    'duration': (datetime.now() - datetime.fromisoformat(preferences.get('metadata', {}).get('time', ''))).total_seconds()
                })
            except Exception as e:
                logger.error("Qwen API 调用失败", exc_info=True, extra={
                    'student_id': student_id,
                    'error_message': str(e)
                })
                raise

            # 使用配置文件中的缓存时间
            cache_timeout = settings.AI_ANALYSIS_CONFIG.get('cache', {}).get('expire_seconds', 720)
            CacheManager.set(cache_key, preferences, timeout=cache_timeout)
            logger.debug("分析结果已写入缓存", extra={
                'cache_key': cache_key,
                'timeout': cache_timeout
            })

        # 缓存命中时可能仍是父子并存的旧结构：落库与返回前统一归一（幂等、不写回缓存）
        preferences = {
            **preferences,
            'major_preference': absorb_child_majors(preferences.get('major_preference') or []),
        }

        self._save_to_profile(student_id, text, preferences, admission_year)
        logger.info("Qwen 需求分析流程完成", extra={
            'student_id': student_id,
            'admission_year': admission_year,
            'preference_count': len(preferences.get('major_preference', []))
        })
        return preferences

    def _generate_cache_key(self, text: str, admission_year: int = None, batch: str = 'ZK', student_id: int = None) -> str:
        """
        生成分析结果的缓存键
        
        Args:
            text: 原始需求文本
            admission_year: 招生年份
            
        Returns:
            缓存键字符串
        """
        year_suffix = f':{admission_year}' if admission_year else ''
        text_hash = hashlib.md5(text.encode('utf-8')).hexdigest()
        # 🔴 Q-14：分析结果依赖考生个体（exam_province / 分数 / exam_type / conflicts），
        #    缓存键必须含 student_id，否则同一句「省内」会跨考生串味。
        scope = f'stu{student_id}' if student_id is not None else 'stu_anon'
        cache_key = CacheManager.get_key('ai_analysis', 'demand', f'qw:{scope}:{text_hash}{year_suffix}:{batch}')
        logger.debug("生成缓存键", extra={'cache_key': cache_key})
        return cache_key

    # 调用阿里云百炼 API
    def _call_qwen_api(self, text: str, admission_year: int, batch: str = 'ZK', student_id: int = None) -> Dict:
        """
        调用通义千问 API 进行需求分析
        
        Args:
            text: 原始需求文本
            admission_year: 招生年份
            
        Returns:
            API 响应解析后的偏好字典
        """
        logger.info("准备调用 Qwen API", extra={
            'text_length': len(text),
            'model': self.model,
            'admission_year': admission_year
        })

        prompt = self._build_prompt(text, admission_year, batch)
        logger.debug("Prompt 构建完成", extra={'prompt_length': len(prompt)})

        # 确保使用正确的模型名称
        model_name = self.model
        start_time = datetime.now()

        for attempt in range(self.max_retries + 1):
            recorded = False   # M4-5：本次 attempt 是否已落 ok=False 留痕（防双记）
            try:
                # 使用多模态对话接口（适用于 Qwen3.5 系列）
                response = MultiModalConversation.call(
                    model=model_name,
                    messages=[
                        {
                            'role': 'system',
                            'content': [{'text': render('demand.analysis.system', {})}]
                        },
                        {
                            'role': 'user',
                            'content': [{'text': prompt}]
                        }
                    ],
                    api_key=self.api_key,
                    temperature=settings.ALIYUN_BAILIAN_CONFIG.get('TEMPERATURE', 0.1),
                    max_tokens=settings.ALIYUN_BAILIAN_CONFIG.get('MAX_TOKENS', 800),
                    timeout=settings.ALIYUN_BAILIAN_CONFIG.get('TIMEOUT', 30),
                    stream=False
                )

                if response.status_code == 200:
                    result_text = response.output.choices[0].message.content[0]['text']
                    duration = (datetime.now() - start_time).total_seconds()
                    logger.info("Qwen API 调用成功", extra={
                        'status_code': response.status_code,
                        'duration': duration,
                        'attempt': attempt + 1
                    })
                    record(source="ai_analysis.QwenAnalyzer", model=model_name,
                           usage=extract_usage(response),
                           latency_ms=int(duration * 1000), attempt=attempt + 1)
                    return self._parse_response(result_text, text, admission_year, batch, student_id)
                else:
                    error_msg = f"API 调用失败 (状态码 {response.status_code}): {response.message}"
                    duration = (datetime.now() - start_time).total_seconds()
                    record(source="ai_analysis.QwenAnalyzer", model=model_name,
                           usage=extract_usage(response),
                           latency_ms=int(duration * 1000),
                           ok=False, attempt=attempt + 1, error=error_msg[:300])
                    recorded = True
                    logger.warning("API 调用未成功", extra={
                        'status_code': response.status_code,
                        'message': response.message,
                        'attempt': attempt + 1
                    })
                    raise Exception(error_msg)

            except Exception as e:
                if attempt == self.max_retries:
                    error_detail = f"Qwen API 调用失败（已重试{self.max_retries}次）: {str(e)}"
                    logger.error("Qwen API 调用最终失败", exc_info=True, extra={
                        'error': error_detail,
                        'text_preview': text[:50]
                    })
                    if not recorded:
                        latency_ms = int((datetime.now() - start_time).total_seconds() * 1000)
                        record(source="ai_analysis.QwenAnalyzer", model=model_name,
                               latency_ms=latency_ms,
                               ok=False, attempt=attempt + 1, error=str(e)[:300])
                    raise RuntimeError(error_detail)
                else:
                    logger.warning("Qwen API 调用失败，准备重试", extra={
                        'attempt': attempt + 1,
                        'max_retries': self.max_retries,
                        'error': str(e)
                    })

    # 构建 Prompt 模板（使用 2 字符代码，根据年份动态调整）
    def _build_prompt(self, text: str, admission_year: int, batch: str = 'ZK') -> str:
        """
        构建发送给 Qwen 模型的 Prompt
        
        Args:
            text: 原始需求文本
            admission_year: 招生年份
            
        Returns:
            构建完成的 Prompt 字符串
        """
        logger.debug("开始构建 Prompt", extra={
            'text_length': len(text),
            'admission_year': admission_year,
            'text_preview': text[:50]
        })

        # 🔴 DATA-9 L2（A+ 定稿）：删除 [:15]/[:30] 硬截断——候选全给、数据驱动（禁硬编码 N）
        provinces = self.region_map['provinces']
        cities = self.region_map['cities']
        
        # 根据年份获取对应的考生类别示例
        year_specific_examples = self._get_candidate_type_examples_for_year(admission_year)
        
        # 构建考生类别示例
        exam_category_examples = []
        for exam_type, categories in year_specific_examples.items():
            for code, name in list(categories.items()):
                exam_type_name = '高考' if exam_type == 'GK' else '高职分类'
                exam_category_examples.append(f"{code}({exam_type_name}-{name})")
        
        # 确定年份说明
        year_note = "2027 年及之前" if admission_year <= 2026 else "2027 年之后"
        version_desc = f"（{year_note}，共{len(year_specific_examples.get('VE', {}))}个类别）"

        idx = self.major_index
        catalog_lines = []
        for cat in idx['cat_order']:
            catalog_lines.append('◆%s' % cat)
            for sub in idx['sub_order'].get(cat, []):
                names = idx['sub_majors'].get((cat, sub), [])
                catalog_lines.append('  ▸%s：%s' % (sub, '、'.join(names)))
        major_catalog = '\n'.join(catalog_lines)

        BATCH_LABELS = {'BK': '本科批', 'ZK': '专科批', 'ZT': '专科提前批'}
        batch_label = BATCH_LABELS.get(batch, '专科批')
        batch_note = ('只能取自《职业教育专业目录（2021年版）》高等职业教育专业目录'
                      if batch in ('ZK', 'ZT') else '本科目录尚未导入，专业名按本科通用名称填写，不做目录校验')

        prompt = render("demand.analysis.user", {
            "text": text,
            "batch_label": batch_label,
            "batch_note": batch_note,
            "major_catalog": major_catalog,
            "provinces": ', '.join(provinces),
            "cities": ', '.join(cities),
            "version_desc": version_desc,
            "exam_category_examples": ', '.join(exam_category_examples[:20]),
            "year_note": year_note,
        })

        logger.info("Prompt 构建完成", extra={
            'prompt_length': len(prompt),
            'admission_year': admission_year,
            'example_count': len(exam_category_examples)
        })
        return prompt

    # 解析 API 响应
    def _parse_response(self, response_text: str, original_text: str, admission_year: int,
                        batch: str = 'ZK', student_id: int = None) -> Dict:
        """
        解析通义千问 API 返回的响应文本
        
        Args:
            response_text: API 返回的原始文本
            original_text: 原始需求文本
            admission_year: 招生年份
            
        Returns:
            解析后的偏好字典
        """
        logger.debug("开始解析 API 响应", extra={
            'response_length': len(response_text),
            'original_text_length': len(original_text),
            'admission_year': admission_year
        })

        json_match = re.search(r'\{[\s\S]*\}', response_text)
        json_str = json_match.group() if json_match else response_text

        try:
            preferences = json.loads(json_str)
            logger.info("API 响应 JSON 解析成功", extra={'json_length': len(json_str)})
        except json.JSONDecodeError as e:
            logger.error("API 响应 JSON 解析失败", exc_info=True, extra={
                'error': str(e),
                'response_preview': response_text[:200]
            })
            raise ValueError(f"JSON 解析失败：{e}")

        preferences = self._validate_and_enhance_data(preferences, original_text, admission_year, batch, student_id)
        logger.info("API 响应已成功解析并增强", extra={
            'preference_keys': list(preferences.keys()),
            'has_metadata': 'metadata' in preferences
        })
        return preferences

    # 地域名闭集归一（DATA-9 L2'）
    def _normalize_region_name(self, raw, vocab, norm):
        """闭集归一：exact → 剥后缀精确 → 单向前缀。未命中返回 None（绝不猜）。
        🔴 前缀必须单向 s.startswith(v)：双向会把「本省」映射到「本溪」（实测）。"""
        if not raw or not raw.strip():
            return None
        n = raw.strip()
        if n in vocab:
            return n
        s = _strip_admin_suffix(n)
        if s in norm:
            return norm[s]
        cands = [v for v in vocab if s.startswith(v)]
        if len(cands) == 1:
            return cands[0]
        return None

    # 验证数据并增强
    def _validate_and_enhance_data(self, preferences: Dict, original_text: str, admission_year: int,
                                   batch: str = 'ZK', student_id: int = None) -> Dict:
        """
        对 AI 解析结果进行验证和增强处理
        
        Args:
            preferences: AI 解析出的原始偏好数据
            original_text: 原始需求文本
            admission_year: 招生年份
            
        Returns:
            验证并增强后的偏好字典
        """
        logger.debug("开始验证并增强 AI 解析数据", extra={
            'original_preference_keys': list(preferences.keys()),
            'original_text_length': len(original_text),
            'admission_year': admission_year
        })

        # —— 专业偏好：闭集归位（CA/SC/EX，KY 取消；1 条不再变 3 条）——
        validated_majors, dropped = [], []
        idx = self.major_index
        levels = levels_for_batch(batch)
        for item in (preferences.get('major_preference') or []):
            raw = (item.get('name') or '').strip()
            if not raw:
                continue
            pri = item.get('pri', 99)
            conf = item.get('conf', 0.5)
            hit = resolve_major_name(raw, levels=levels)
            if hit:
                validated_majors.append({'name': raw, 'cat': hit[0], 'sub': hit[1],
                                         'lvl': 'EX', 'pri': pri, 'conf': conf})
                continue
            hit = idx['subs'].get(raw)
            if hit:
                validated_majors.append({'name': raw, 'cat': hit, 'sub': raw,
                                         'lvl': 'SC', 'pri': pri, 'conf': conf})
                continue
            if raw in idx['cats']:
                validated_majors.append({'name': raw, 'cat': raw, 'sub': '',
                                         'lvl': 'CA', 'pri': pri, 'conf': conf})
                continue
            dropped.append({'name': raw, 'reason': 'not_in_catalog'})
        preferences['major_preference'] = absorb_child_majors(validated_majors)
        preferences['dropped'] = dropped           # 只回响应，落库前剔除（见 _save_to_profile）

        # 验证地区偏好（DATA-9 L2'：闭集归一 + 回写规范值；🔴 前缀单向，禁双向匹配）
        # 🔴 Q-11：相对词（省内/省外/省内省外都可以）先走 _resolve_relative_region，
        #    失败后才落回原归一逻辑；相对词解析失败必须留痕，禁静默丢弃。
        if 'region_preference' in preferences and preferences['region_preference']:
            exam_province = ''
            if student_id:
                exam_province = (
                    Student.objects.filter(pk=student_id)
                    .values_list('exam_province', flat=True).first() or ''
                ).strip()
            validated_regions, unresolved = [], []
            _rel_rsn = {
                'IN': '省内（按考生高考省份）',
                'OUT': '省外（除本省外全部省份）',
                'ANY': '省内省外均可（全国）',
            }
            for region_item in preferences['region_preference']:
                kind, payload = _resolve_relative_region(
                    region_item.get('prv'), exam_province, self.region_map['provinces'])
                if kind:
                    base_pri = region_item.get('pri', 1)
                    for step, p in enumerate(payload if isinstance(payload, list) else [payload]):
                        validated_regions.append({
                            'prv': p,
                            'cty': None,
                            'lvl': 'PV',
                            # 🔴 展开行 pri 逐条递增，避免前端排序抖动
                            'pri': base_pri + step,
                            'rsn': region_item.get('rsn') or _rel_rsn[kind],
                            'scope': kind,
                        })
                    continue

                prv = self._normalize_region_name(
                    region_item.get('prv'), self.region_map['provinces'], self._prov_norm)
                cty = self._normalize_region_name(
                    region_item.get('cty'), self.region_map['cities'], self._city_norm)

                if prv or cty:
                    region_item['prv'] = prv          # 🔴 回写规范值（None 即脏值清除）
                    region_item['cty'] = cty
                    # 🔴 BE-W18：地域粒度 PR→PV（PR 同时是 special_req「体面」与
                    #    school_nature「民办」，多义易串味）。CI=省+市，PV=仅省份。
                    region_item['lvl'] = 'CI' if (prv and cty) else 'PV'
                    validated_regions.append(region_item)
                else:
                    unresolved.append(region_item.get('prv'))

            preferences['region_preference'] = validated_regions
            if unresolved:
                # 🔴 禁静默丢弃：多为 exam_province 缺失所致，留痕便于排查
                preferences.setdefault('dropped', []).extend(
                    {'name': str(x), 'reason': 'unresolved_region'} for x in unresolved
                )
            logger.debug("地区偏好验证完成", extra={
                'validated_count': len(validated_regions),
                'unresolved_count': len(unresolved),
                'exam_province': exam_province,
            })

        # —— 候选维度偏好（v3）——
        NATURE = {'PU', 'PR', 'SF', 'HM', 'OB'}
        CAT6 = {'高本贯通', '定向专业', '闽台合作', '中外合作', '公费师范', '面向招生'}
        CAREER = {'EM', 'PG', 'CS', 'EN', 'SA', 'UB'}
        SPECIAL = {'PA', 'HE', 'HS', 'ST', 'DC', 'MI', 'LI'}
        src = preferences.get('dim_pref') or {}
        # 🔴 BE-W17-5：办学层次与报考批次脱钩（Lzy 11-11 裁定）。
        #    school_level 是考生意愿（可多选），batch 是系统派生的报考资格，两者不再互相覆盖。
        #    读兼容：旧档案 / 旧分析记录里是字符串 'JC'，新契约为数组。
        _raw_sl = src.get('school_level')
        if isinstance(_raw_sl, (list, tuple)):
            _sl = [x for x in _raw_sl if isinstance(x, str) and x in {'UG', 'JC'}]
        elif isinstance(_raw_sl, str):
            _sl = [_raw_sl] if _raw_sl in {'UG', 'JC'} else []
        else:
            _sl = []
        # 🔴 BE-W17-4（一）：LF/NH 已从码表裁掉（语义由 tuition_max / region_preference 承载）。
        #    兜底：旧提示词（v1/v2 回滚）或模型幻觉仍可能吐这两码 ⇒ 降级为 other 短句，禁静默丢弃。
        LEGACY_SP_OTHER = {'LF': '学费低', 'NH': '离家近'}
        _raw_sp = [x for x in (src.get('special_req') or []) if isinstance(x, str)]
        # 🔴 BE-W18：PR(体面) 已换码为 DC。PR 在 school_nature 里是「民办」、在
        #    region_preference.lvl 里是「仅省份」—— 多字段重码极易串味。旧提示词(v1/v2)
        #    与模型幻觉仍会吐 PR ⇒ 读兼容重命名为 DC，禁静默丢弃。
        _LEGACY_SP_RENAME = {'PR': 'DC'}
        _sp = []
        for _x in _raw_sp:
            _y = _LEGACY_SP_RENAME.get(_x, _x)
            if _y in SPECIAL and _y not in _sp:
                _sp.append(_y)
        _other = [str(x).strip() for x in (src.get('other') or []) if str(x).strip()]
        for _c in _raw_sp:
            _txt = LEGACY_SP_OTHER.get(_c)
            if _txt and _txt not in _other:
                _other.append(_txt)
        _other = _other[:5]
        # 🔴 PU 归 school_nature（Lzy 11-12 裁定）：模型仍可能把「公办」吐进 special_req
        #    ⇒ 剔除后转投 school_nature，禁静默丢弃（与 LF/NH 降级 other 同原则）。
        _sp_to_nature = {x for x in _raw_sp if x == 'PU'}

        # 🔴 BE-W17-4（二）：career_goal 单值 → 数组。读兼容：字符串包一层；写恒为数组。
        _raw_cg = src.get('career_goal')
        if isinstance(_raw_cg, (list, tuple)):
            _cg = [x for x in _raw_cg if isinstance(x, str) and x in CAREER]
        elif isinstance(_raw_cg, str):
            _cg = [_raw_cg] if _raw_cg in CAREER else []
        else:
            _cg = []

        tuition = src.get('tuition_max')
        try:
            tuition = int(tuition) if tuition is not None else None
            if tuition is not None and tuition <= 0:
                tuition = None
        except (TypeError, ValueError):
            tuition = None
        preferences['dim_pref'] = {
            'school_nature': sorted({x for x in (src.get('school_nature') or []) if x in NATURE} | _sp_to_nature),
            'school_level': _sl,
            'school_category': [x for x in (src.get('school_category') or []) if x in {'98', '21', 'DF'}],
            'candidate_categories': [x for x in (src.get('candidate_categories') or []) if x in CAT6],
            'tuition_max': tuition,
            'career_goal': _cg,
            'special_req': _sp,
            'other': _other,
        }

        # 🔴 模型多吐的已废止键一律清掉（提示词删了，这里再兜一层）
        for legacy in ('risk_tol', 'sch_type', 'score_req', 'exam_category', 'constraint_req'):
            preferences.pop(legacy, None)

        preferences['metadata'] = {
            'time': datetime.now().isoformat(),
            'model': self.model,
            'len': len(original_text),
            'src': 'QW',
            'admission_year': admission_year,
            'map_version': 'before_2027' if admission_year <= 2026 else 'after_2027',
            'batch': batch
        }

        # Q-12：语义矛盾提示（旁路，只提示不阻断；失败即静默）
        try:
            from .DemandConflictDetector import detect as _detect_conflicts
            _st = Student.objects.filter(pk=student_id).first() if student_id else None
            preferences['conflicts'] = _detect_conflicts(_st, preferences, original_text)
        except Exception:        # noqa: BLE001 — 提示是旁路，绝不连累分析结果
            logger.exception('接入矛盾检测失败（已降级为空提示）')
            preferences['conflicts'] = []

        logger.info("AI 解析数据验证与增强完成", extra={
            'final_keys': list(preferences.keys()),
            'has_metadata': 'metadata' in preferences
        })
        return preferences

    # 保存到 StudentProfile
    def _save_to_profile(self, student_id: int, text: str, preferences: Dict, admission_year: int = None):
        """
        将分析结果保存到学生档案
        
        Args:
            student_id: 学生 ID
            text: 原始需求文本
            preferences: 分析得到的偏好字典
            admission_year: 招生年份
        """
        logger.info("开始保存分析结果到学生档案", extra={
            'student_id': student_id,
            'raw_text_length': len(text),
            'preference_count': len(preferences.get('major_preference', [])),
            'admission_year': admission_year
        })

        try:
            student = Student.objects.get(pk=student_id)

            to_save = {k: v for k, v in preferences.items() if k != 'dropped'}
            profile, created = StudentProfile.objects.get_or_create(
                student=student,
                defaults={
                    'raw_demand': text,
                    'preferences': to_save
                }
            )

            if not created:
                profile.raw_demand = text
                profile.preferences = to_save
                profile.save()
                logger.info("学生档案更新成功", extra={'student_id': student_id, 'operation': 'update'})
            else:
                logger.info("学生档案创建成功", extra={'student_id': student_id, 'operation': 'create'})

        except Student.DoesNotExist:
            logger.error("学生不存在", extra={'student_id': student_id})
            raise ValueError(f"学生 {student_id} 不存在")
        except Exception as e:
            logger.error("保存学生档案时发生异常", exc_info=True, extra={
                'student_id': student_id,
                'error_message': str(e)
            })
            raise RuntimeError(f"保存失败：{e}")
