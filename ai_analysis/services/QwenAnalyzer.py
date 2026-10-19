from common.utils.CacheManager import CacheManager
from dashscope import MultiModalConversation
from .dashscope_setup import setup_dashscope
from .llm_usage import extract_usage, record   # M4-5：用量观测唯一收口（旁路，绝不影响业务）
setup_dashscope()  # M2-4：统一设置专属域名 base_http_api_url
from datetime import datetime
from django.conf import settings
from typing import Dict, Optional
from core_data.models import MajorCatalog, University
from workflow.models import Student, StudentProfile
import numpy as np
import json
import hashlib
import re
import logging

logger = logging.getLogger(__name__)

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

    # 加载真实的专业和院校数据
    def _load_real_data(self):
        logger.info("开始加载真实数据到分析器")

        cache_key = CacheManager.get_key('core_data', 'major', 'category_map')
        self.major_category_map = CacheManager.get(cache_key)

        if not self.major_category_map:
            logger.debug("专业分类映射未命中缓存，正在从数据库加载")
            self.major_category_map = {}
            categories = MajorCatalog.objects.values(
                'major_category', 'sub_category', 'major_name'
            ).distinct()

            for item in categories:
                category = item['major_category']
                if category not in self.major_category_map:
                    self.major_category_map[category] = []
                self.major_category_map[category].append({
                    'name': item['major_name'],
                    'sub_category': item['sub_category']
                })

            CacheManager.set(cache_key, self.major_category_map, timeout=86400)
            logger.info("专业分类映射已重新加载并缓存", extra={'category_count': len(self.major_category_map)})

        cache_key = CacheManager.get_key('core_data', 'university', 'region_map')
        self.region_map = CacheManager.get(cache_key)

        if not self.region_map:
            logger.debug("地域信息映射未命中缓存，正在从数据库加载")
            self.region_map = {
                'provinces': list(University.objects.values_list('region', flat=True).distinct()),
                'cities': list(University.objects.values_list('city', flat=True).distinct()),
                'region_types': dict(University.REGION_TYPE_CHOICES),
                'city_types': dict(University.CITY_TYPE_CHOICES),
            }
            CacheManager.set(cache_key, self.region_map, timeout=86400)
            logger.info("地域信息映射已重新加载并缓存", extra={'province_count': len(self.region_map['provinces'])})

        # 加载考生类别示例（分 2027 年前后两个版本）
        self._load_candidate_type_examples()
        logger.info("真实数据加载完成", extra={
            'major_categories_loaded': len(self.major_category_map),
            'provinces_loaded': len(self.region_map['provinces'])
        })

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

    def analyze_and_save(self, student_id: int, text: str, admission_year: int = None) -> Dict:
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

        cache_key = self._generate_cache_key(text, admission_year)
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
                preferences = self._call_qwen_api(text, admission_year)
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
            cache_timeout = settings.AI_ANALYSIS_CONFIG.get('cache', {}).get('expire_seconds', 7200)
            CacheManager.set(cache_key, preferences, timeout=cache_timeout)
            logger.debug("分析结果已写入缓存", extra={
                'cache_key': cache_key,
                'timeout': cache_timeout
            })

        self._save_to_profile(student_id, text, preferences, admission_year)
        logger.info("Qwen 需求分析流程完成", extra={
            'student_id': student_id,
            'admission_year': admission_year,
            'preference_count': len(preferences.get('major_preference', []))
        })
        return preferences

    def _generate_cache_key(self, text: str, admission_year: int = None) -> str:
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
        cache_key = CacheManager.get_key('ai_analysis', 'demand', f'qw:{text_hash}{year_suffix}')
        logger.debug("生成缓存键", extra={'cache_key': cache_key})
        return cache_key

    # 调用阿里云百炼 API
    def _call_qwen_api(self, text: str, admission_year: int) -> Dict:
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

        prompt = self._build_prompt(text, admission_year)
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
                            'content': [{'text': '你是一名高考志愿填报专家，请快速分析并返回 JSON 格式结果。'}]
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
                    return self._parse_response(result_text, text, admission_year)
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
    def _build_prompt(self, text: str, admission_year: int) -> str:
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

        major_categories = list(self.major_category_map.keys())[:20]
        provinces = self.region_map['provinces'][:15]
        cities = self.region_map['cities'][:30]
        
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

        prompt = f"""你是一名高考志愿填报专家，请分析以下学生需求文本。

        输入文本："{text}"
        
        参考数据：
        【高职（专科）专业大类】：{', '.join(major_categories)}
        【可选省份】：{', '.join(provinces)}
        【可选城市】：{', '.join(cities)}
        【考生类别示例】{version_desc}：{', '.join(exam_category_examples[:20])}
        
        请严格按照以下 JSON 格式返回（使用 2 字符代码）：
        {{
            "major_preference": [
                {{"name": "专业名称", "cat": "专业大类", "lvl": "EX/CA/KY", "pri": 1, "conf": 0.9}}
            ],
            "region_preference": [
                {{"prv": "省份", "cty": "城市", "lvl": "PR/CI", "pri": 1, "rsn": "原因"}}
            ],
            "sch_type": "UG/JC/98/21/DF/GA/PR/ZF 或 null",
            "career_goal": "EM/PG/CS/EN/SA/UB 或 null",
            "score_req": {{
                "exp_score": 数字或 null,
                "exp_rank": 数字或 null,
                "score_range": {{"min": 数字，"max": 数字}} 或 null
            }},
            "special_req": ["PA", "HE", "HS", "ST", ...],
            "risk_tol": "AG/BA/CO",
            "exam_category": {{
                "type": "GK/VE",
                "category": "WL/LS/CP/YW/JG/...",
                "lvl": "EX/KY",
                "conf": 0.9
            }} 或 null,
            "constraint_req": {{
                "tuition_pref": "NA/LF/HT",
                "tuition_max": 数字或 null,
                "target_region_only": true/false
            }},
            "metadata": {{
                "time": "ISO 时间戳",
                "model": "模型版本",
                "len": 数字,
                "admission_year": 数字
            }}
        }}
        
        代码说明：
        - major_preference.lvl: EX(精确)/CA(大类)/KY(关键词)
        - region_preference.lvl: PR(省份)/CI(城市)
        - sch_type: UG(本科)/JC(专科)/98(985)/21(211)/DF(双一流)/GA(公办)/PR(民办)/ZF(中外合作)
        - career_goal: EM(就业)/PG(考研)/CS(考公)/EN(创业)/SA(留学)/UB(专升本)
        - special_req: PA(包分配)/HE(好就业)/HS(工资高)/ST(稳定)/PR(体面)/MI(当兵)/LI(考编)/PU(公办)/LF(学费低)/NH(离家近)
        - risk_tol: AG(激进)/BA(稳健)/CO(保守)
        - exam_category.type: GK(普通高考)/VE(高职分类考试)
        - exam_category.category: 
          * 高考：WL(物理组)/LS(历史组)
          * 高职分类（{year_note}）：请参考上面的【考生类别示例】，注意不同年份类别设置不同
        - exam_category.lvl: EX(明确说明)/KY(推断)
        - constraint_req.tuition_pref: NA(无要求)/LF(低学费)/HT(高学费也可)
        - constraint_req.tuition_max: 可接受的最高学费（元/年），如 5000
        - constraint_req.target_region_only: 是否只考虑定向/面向特定地区的专业
        
        重要提示：
        1. 必须根据招生年份使用正确的考生类别体系：
           - 2027 年及之前：使用旧版类别（28 个）
           - 2027 年之后：使用新版类别（13 个）
        2. 优先填写文本中明确提到的信息
        3. 无法确定的字段填 null
        4. conf 范围 0-1，表示置信度
        5. pri 从 1 开始递增，1 表示最优先
        6. exam_category：如果用户提到"物理组"、"历史组"或高职类别，请填写
        7. constraint_req：如果用户提到学费相关或定向招生，请填写
        8. 如果文本中包含口语化表达（如"想学"、"打算报"），请理解为专业偏好
        9. 如果文本中提到地域（如"想在杭州"、"最好是福建"），请填写 region_preference
        
        请直接返回 JSON，不要有任何解释。"""

        logger.info("Prompt 构建完成", extra={
            'prompt_length': len(prompt),
            'admission_year': admission_year,
            'example_count': len(exam_category_examples)
        })
        return prompt

    # 解析 API 响应
    def _parse_response(self, response_text: str, original_text: str, admission_year: int) -> Dict:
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

        preferences = self._validate_and_enhance_data(preferences, original_text, admission_year)
        logger.info("API 响应已成功解析并增强", extra={
            'preference_keys': list(preferences.keys()),
            'has_metadata': 'metadata' in preferences
        })
        return preferences

    # 验证数据并增强
    def _validate_and_enhance_data(self, preferences: Dict, original_text: str, admission_year: int) -> Dict:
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

        # 验证专业偏好
        if 'major_preference' in preferences and preferences['major_preference']:
            validated_majors = []
            for major_item in preferences['major_preference']:
                major_name = major_item.get('name')
                if major_name:
                    exists = MajorCatalog.objects.filter(major_name=major_name).exists()

                    if exists:
                        major_item['lvl'] = 'EX'
                        validated_majors.append(major_item)
                    else:
                        category = major_item.get('cat')
                        if category and category in self.major_category_map:
                            sample_majors = self.major_category_map[category][:3]
                            for sample in sample_majors:
                                validated_majors.append({
                                    'name': sample['name'],
                                    'cat': category,
                                    'lvl': 'CA',
                                    'pri': major_item.get('pri', 99),
                                    'conf': major_item.get('conf', 0.5) * 0.8
                                })

            preferences['major_preference'] = validated_majors
            logger.debug("专业偏好验证完成", extra={'validated_count': len(validated_majors)})

        # 验证地区偏好
        if 'region_preference' in preferences and preferences['region_preference']:
            validated_regions = []
            for region_item in preferences['region_preference']:
                prv = region_item.get('prv')
                cty = region_item.get('cty')

                valid_prv = prv in self.region_map['provinces'] if prv else False
                valid_cty = cty in self.region_map['cities'] if cty else False

                if valid_prv or valid_cty:
                    if valid_prv and valid_cty:
                        region_item['lvl'] = 'CI'
                    elif valid_prv:
                        region_item['lvl'] = 'PR'
                    validated_regions.append(region_item)

            preferences['region_preference'] = validated_regions
            logger.debug("地区偏好验证完成", extra={'validated_count': len(validated_regions)})

        # 验证考试类别（根据年份验证类别有效性）
        if 'exam_category' in preferences and preferences['exam_category']:
            exam_cat = preferences['exam_category']
            if exam_cat.get('type') not in ['GK', 'VE']:
                exam_cat['type'] = 'GK'  # 默认高考
                logger.debug("考试类型无效，已修正为默认值", extra={'corrected_value': 'GK'})

            # 设置默认置信度
            if 'conf' not in exam_cat:
                exam_cat['conf'] = 0.8
            if 'lvl' not in exam_cat:
                exam_cat['lvl'] = 'KY'

            # 添加年份和版本信息
            exam_cat['admission_year'] = admission_year
            exam_cat['map_version'] = 'before_2027' if admission_year <= 2026 else 'after_2027'

        # 验证约束条件
        if 'constraint_req' not in preferences:
            preferences['constraint_req'] = {
                'tuition_pref': 'NA',
                'tuition_max': None,
                'target_region_only': False
            }
            logger.debug("约束条件为空，已填充默认值")
        else:
            const_req = preferences['constraint_req']
            # 确保字段完整
            if 'tuition_pref' not in const_req:
                const_req['tuition_pref'] = 'NA'
            if 'tuition_max' not in const_req:
                const_req['tuition_max'] = None
            if 'target_region_only' not in const_req:
                const_req['target_region_only'] = False

        preferences['metadata'] = {
            'time': datetime.now().isoformat(),
            'model': self.model,
            'len': len(original_text),
            'src': 'QW',
            'admission_year': admission_year,
            'map_version': 'before_2027' if admission_year <= 2026 else 'after_2027'
        }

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