from common.utils.CacheManager import CacheManager
from datetime import datetime
from django.conf import settings
from transformers import BertTokenizer, BertModel
from typing import Dict, List, Optional
from core_data.models import MajorCatalog, University
from workflow.models import Student, StudentProfile
import os
import re
import torch
import hashlib
import logging

logger = logging.getLogger('BERTAnalyzer')

class BERTDemandAnalyzer:
    def __init__(self):
        # 从配置中获取模型路径
        bert_config = settings.AI_ANALYSIS_CONFIG.get('bert', {})
        model_name = bert_config.get('model_name', 'bert-base-chinese')
        cache_dir = bert_config.get('cache_dir')
        custom_model_path = bert_config.get('custom_model_path')
        
        # 优先使用自定义模型路径（微调后的模型），其次使用缓存目录
        model_path = custom_model_path if custom_model_path else cache_dir
        
        # 如果指定了本地路径，尝试从本地加载
        if model_path and os.path.exists(model_path):
            # 检查是否是 Hugging Face 格式的缓存目录
            hf_cache_dir = os.path.join(model_path, 'models--bert-base-chinese', 'snapshots')
            
            if os.path.exists(hf_cache_dir):
                # 找到最新的快照目录
                snapshots = [d for d in os.listdir(hf_cache_dir) if os.path.isdir(os.path.join(hf_cache_dir, d))]
                if snapshots:
                    latest_snapshot = os.path.join(hf_cache_dir, snapshots[0])
                    vocab_file = os.path.join(latest_snapshot, 'vocab.txt')
                    config_file = os.path.join(latest_snapshot, 'config.json')
                    
                    if (os.path.exists(vocab_file) and os.path.isfile(vocab_file) and
                        os.path.exists(config_file) and os.path.isfile(config_file)):
                        self.tokenizer = BertTokenizer.from_pretrained(
                            latest_snapshot,
                            local_files_only=True  # 只从本地加载，不尝试下载
                        )
                        self.model = BertModel.from_pretrained(
                            latest_snapshot,
                            local_files_only=True
                        )
                        logger.info("成功从 HuggingFace 缓存目录加载 BERT 模型", extra={'path': latest_snapshot})

            # 如果不是 HF 格式，尝试直接加载目录
            if not hasattr(self, 'tokenizer'):
                vocab_file = os.path.join(model_path, 'vocab.txt')
                config_file = os.path.join(model_path, 'config.json')
                
                if (os.path.exists(vocab_file) and os.path.isfile(vocab_file) and
                    os.path.exists(config_file) and os.path.isfile(config_file)):
                    self.tokenizer = BertTokenizer.from_pretrained(
                        model_path,
                        local_files_only=True
                    )
                    self.model = BertModel.from_pretrained(
                        model_path,
                        local_files_only=True
                    )
                    logger.info("成功从本地目录加载 BERT 模型", extra={'path': model_path})

        # 如果本地加载失败，尝试从网络下载
        if not hasattr(self, 'tokenizer'):
            os.environ['HF_ENDPOINT'] = 'https://hf-mirror.com'  # 使用国内镜像
            
            try:
                self.tokenizer = BertTokenizer.from_pretrained(
                    model_name,
                    cache_dir=cache_dir,
                )
                self.model = BertModel.from_pretrained(
                    model_name,
                    cache_dir=cache_dir,
                )
                logger.warning("未找到本地模型，已从网络下载", extra={'model': model_name, 'cache_dir': cache_dir})
            except Exception as e:
                logger.critical("BERT 模型加载失败：本地文件不完整且无法从网络下载", exc_info=True)
                raise RuntimeError(f"BERT模型加载失败：本地文件不完整且无法从网络下载")
        
        # 统一的后续初始化代码
        self.model.eval()
        self.device = torch.device('cuda' if torch.cuda.is_available() else 'cpu')
        self.model.to(self.device)

        self._load_real_data()
        logger.info("BERT 分析器初始化完成", extra={'device': self.device.type})

    # 加载真实数据
    def _load_real_data(self):
        cache_key = CacheManager.get_key('core_data', 'major', 'keyword_map')
        self.major_keyword_map = CacheManager.get(cache_key)

        if not self.major_keyword_map:
            logger.info("专业关键词映射未命中缓存，正在重建")
            self.major_keyword_map = {}
            majors = MajorCatalog.objects.values('major_name', 'major_category')
            for major in majors:
                name = major['major_name']
                for i in range(len(name)):
                    keyword = name[i:i+2]
                    if len(keyword) >= 2:
                        if keyword not in self.major_keyword_map:
                            self.major_keyword_map[keyword] = []
                        self.major_keyword_map[keyword].append({
                            'name': name,
                            'cat': major['major_category']
                        })
            
            CacheManager.set(cache_key, self.major_keyword_map, timeout=86400)
            logger.debug("专业关键词映射已构建并缓存", extra={'count': len(self.major_keyword_map)})
        else:
            logger.debug("专业关键词映射命中缓存", extra={'size': len(self.major_keyword_map)})

        cache_key = CacheManager.get_key('core_data', 'university', 'region_map')
        self.region_map = CacheManager.get(cache_key)

        if not self.region_map:
            logger.info("地区映射未命中缓存，正在重建")
            self.region_map = {
                'provinces': list(University.objects.values_list('region', flat=True).distinct()),
                'cities': list(University.objects.values_list('city', flat=True).distinct()),
            }
            CacheManager.set(cache_key, self.region_map, timeout=86400)
            logger.debug("地区映射已构建并缓存", extra={'province_count': len(self.region_map['provinces']), 'city_count': len(self.region_map['cities'])})
        else:
            logger.debug("地区映射命中缓存")

        # 加载考生类别映射（分版本）
        self._load_candidate_type_maps()

    # 加载高职分类考试的考生类别映射（分 2027 前后两个版本）
    def _load_candidate_type_maps(self):
        # 2027 年及之前使用的类别（旧版）
        self.candidate_type_map_before_2027 = {
            'GS': ['高中生', '普高生', '普通高中生'],
            'NL': ['农林', '农业', '林业'],
            'XM': ['畜牧', '兽医', '动物'],
            'FY': ['渔业', '水产'],
            'TM': ['土木', '工程'],
            'ZZ': ['制造', '加工'],
            'DG': ['电工', '电气', '电力'],
            'DZ': ['电子', '通信'],
            'HG': ['化工', '化学工程'],
            'MZ': ['纺织', '服装'],
            'FZ': ['服装', '服饰'],
            'SP': ['食品', '营养'],
            'QC': ['汽车', '车辆'],
            'GD': ['轨道', '地铁', '轻轨', '城市轨道交通'],
            'TD': ['铁道', '铁路', '铁道运输'],
            'HY': ['航运', '航海', '物流', '航运技术管理'],
            'CP': ['计算机', '软件', '编程'],
            'YW': ['医卫', '医学', '护理', '药学', '医疗', '医药卫生'],
            'XS': ['形象设计', '美容', '化妆'],
            'CJ': ['财经', '会计', '财务', '财经管理'],
            'SM': ['商贸', '营销', '商务', '商贸管理'],
            'WG': ['物流', '供应链', '物流管理'],
            'LY': ['旅游', '酒店', '餐饮', '旅游服务'],
            'CY': ['餐饮', '烹饪', '厨师'],
            'MS': ['美术', '设计', '美术与设计'],
            'YY': ['音乐', '表演', '艺术', '音乐与表演'],
            'GB': ['广播', '影视', '传媒', '广播影视'],
            'TY': ['体育', '运动'],
            'JY': ['教育', '师范', '教师'],
            'BG': ['办公', '文秘', '行政', '办公事务'],
            'GG': ['公共管理', '行政', '社会服务', '公共管理与服务'],
        }
        
        # 2027 年之后使用的类别（新版）
        self.candidate_type_map_after_2027 = {
            'GS': ['高中生', '普高生', '普通高中生'],
            'SW': ['生物'],
            'TJ': ['土建', '土木', '建筑'],
            'HX': ['化学'],
            'JX': ['机械', '机电'],
            'DG': ['电工', '电气', '电力'],
            'MS': ['美术', '设计'],
            'XX': ['信息', '计算机', '软件', '网络'],
            'YW': ['医卫', '医学', '护理', '药学', '医疗'],
            'JG': ['经管', '经济', '管理', '财经', '会计', '金融'],
            'JY': ['教育', '师范', '教师'],
            'LY': ['旅游', '酒店', '餐饮'],
            'BY': ['表演', '音乐', '艺术'],
        }
        
        # 默认使用新版（会在分析时根据年份调整）
        self.candidate_type_map = self.candidate_type_map_after_2027
        logger.debug("考生类别映射加载完成", extra={'before_2027_count': len(self.candidate_type_map_before_2027), 'after_2027_count': len(self.candidate_type_map_after_2027)})
        
    def _get_candidate_type_map_for_year(self, admission_year: int) -> Dict:
        """
        根据招生年份返回对应的考生类别映射
        
        Args:
            admission_year: 招生年份
            
        Returns:
            对应的类别映射字典
        """
        if admission_year <= 2026:
            return self.candidate_type_map_before_2027
        else:
            return self.candidate_type_map_after_2027

    def analyze_and_save(self, student_id: int, text: str, admission_year: int = None) -> Dict:
        """
        分析需求并保存到 StudentProfile
        
        Args:
            student_id: 学生 ID
            text: 原始需求文本
            admission_year: 招生年份（可选，如果不提供则尝试从文本中提取或默认为当前年份）
        """
        logger.info("开始分析学生需求", extra={
            'student_id': student_id,
            'text_length': len(text),
            'admission_year': admission_year
        })
        
        # 如果未提供招生年份，尝试从文本中提取或使用当前年份
        if admission_year is None:
            admission_year = self._extract_admission_year_from_text(text)
            if admission_year is None:
                admission_year = datetime.now().year
                logger.debug("未能从文本提取年份，使用当前年份", extra={'year': admission_year})
            else:
                logger.debug("从文本中提取招生年份", extra={'year': admission_year})
        else:
            logger.debug("使用传入的招生年份", extra={'year': admission_year})

        cache_key = self._generate_cache_key(text, admission_year)
        cached_result = CacheManager.get(cache_key)

        if cached_result:
            logger.info("缓存命中，跳过 BERT 推理", extra={'key': cache_key})
            preferences = cached_result
        else:
            logger.info("缓存未命中，执行 BERT 推理", extra={'key': cache_key})
            preferences = self._analyze_with_bert(text, admission_year)
            
            # 使用配置文件中的缓存时间
            cache_timeout = settings.AI_ANALYSIS_CONFIG.get('cache', {}).get('expire_seconds', 7200)
            CacheManager.set(cache_key, preferences, timeout=cache_timeout)
            logger.debug("BERT 分析结果已缓存", extra={'timeout': cache_timeout})

        try:
            self._save_to_profile(student_id, text, preferences, admission_year)
            logger.info("学生偏好已保存至档案", extra={'student_id': student_id})
        except Exception as e:
            logger.error("保存学生偏好失败", exc_info=True, extra={'student_id': student_id})
            raise

        return preferences

    def _generate_cache_key(self, text: str, admission_year: int = None) -> str:
        year_suffix = f':{admission_year}' if admission_year else ''
        text_hash = hashlib.md5(text.encode('utf-8')).hexdigest()
        return CacheManager.get_key('ai_analysis', 'demand', f'bt:{text_hash}{year_suffix}')

    # 从文本中提取招生年份
    def _extract_admission_year_from_text(self, text: str) -> Optional[int]:
        # 匹配类似"2025 年"、"2026 级"等
        year_pattern = r'(202\d|203\d)\s*(?:年 | 级)'
        match = re.search(year_pattern, text)
        if match:
            year = int(match.group(1))
            logger.debug("从文本中提取到招生年份", extra={'year': year})
            return year
        return None

    # 使用 BERT 进行语义分析
    def _analyze_with_bert(self, text: str, admission_year: int) -> Dict:
        logger.debug("开始 BERT tokenizer 处理", extra={'text_length': len(text)})
        inputs = self.tokenizer(
            text, 
            return_tensors='pt', 
            padding=True, 
            truncation=True, 
            max_length=512,
            return_attention_mask=True
        )

        inputs = {k: v.to(self.device) for k, v in inputs.items()}

        with torch.no_grad():
            outputs = self.model(**inputs)
            cls_embedding = outputs.last_hidden_state[:, 0, :]

        cls_vector = cls_embedding.cpu().numpy()[0]
        logger.debug("BERT 模型推理完成", extra={'vector_shape': cls_vector.shape})

        preferences = self._extract_preferences(text, cls_vector, admission_year)
        logger.info("结构化偏好提取完成", extra={'preference_keys': list(preferences.keys())})
        return preferences

    # 提取结构化偏好（使用 2 字符代码）
    def _extract_preferences(self, text: str, embedding, admission_year: int) -> Dict:
        preferences = {
            'major_preference': self._extract_major_pref(text),
            'region_preference': self._extract_region_pref(text),
            'sch_type': self._extract_school_type(text),
            'career_goal': self._extract_career_goal(text),
            'score_req': self._extract_score_req(text),
            'special_req': self._extract_special_req(text),
            'risk_tol': self._assess_risk_tolerance(text),
            'exam_category': self._extract_exam_category(text, admission_year),
            'constraint_req': self._extract_constraint_req(text),
            'metadata': {
                'time': datetime.now().isoformat(),
                'model': 'bert-base-cn',
                'len': len(text),
                'src': 'BT',
                'admission_year': admission_year
            }
        }
        return preferences

    # 提取专业偏好
    def _extract_major_pref(self, text: str) -> List[Dict]:
        majors = []
        matched_keywords = []
        for keyword, major_list in self.major_keyword_map.items():
            if keyword in text:
                matched_keywords.append(keyword)
                for major in major_list[:2]:
                    majors.append({
                        'name': major['name'],
                        'cat': major['cat'],
                        'lvl': 'KY',
                        'pri': len(majors) + 1,
                        'conf': 0.6
                    })
        logger.debug("专业偏好匹配完成", extra={'matched_keywords': matched_keywords, 'result_count': len(majors)})
        return majors[:5]

    # 提取地域偏好
    def _extract_region_pref(self, text: str) -> List[Dict]:
        regions = []
        provinces_found = []
        cities_found = []
        for province in self.region_map['provinces']:
            if province in text:
                provinces_found.append(province)
                regions.append({
                    'prv': province,
                    'cty': None,
                    'lvl': 'PR',
                    'pri': len(regions) + 1,
                    'rsn': '用户明确要求'
                })
        for city in self.region_map['cities']:
            if city in text:
                cities_found.append(city)
                regions.append({
                    'prv': None,
                    'cty': city,
                    'lvl': 'CI',
                    'pri': len(regions) + 1,
                    'rsn': '用户明确要求'
                })
        logger.debug("地域偏好匹配完成", extra={'provinces': provinces_found, 'cities': cities_found})
        return regions[:5]

    # 提取学校类型
    def _extract_school_type(self, text: str) -> Optional[str]:
        type_map = {
            '本科': 'UG',
            '专科': 'JC',
            '高职': 'JC',
            '大专': 'JC',
            '985': '98',
            '211': '21',
            '双一流': 'DF',
            '公办': 'GA',
            '民办': 'PR',
            '中外合作': 'ZF',
        }
        for keyword, code in type_map.items():
            if keyword in text:
                logger.debug("匹配到学校类型", extra={'keyword': keyword, 'code': code})
                return code
        return None

    # 提取职业目标
    def _extract_career_goal(self, text: str) -> Optional[str]:
        goal_map = {
            '就业': 'EM',
            '工作': 'EM',
            '考研': 'PG',
            '读研': 'PG',
            '考公': 'CS',
            '公务员': 'CS',
            '创业': 'EN',
            '出国': 'SA',
            '留学': 'SA',
            '专升本': 'UB',
        }
        
        for keyword, code in goal_map.items():
            if keyword in text:
                logger.debug("匹配到职业目标", extra={'keyword': keyword, 'code': code})
                return code
        
        return None

    # 提取分数要求
    def _extract_score_req(self, text: str) -> Optional[Dict]:
        score_info = {}
        
        score_pattern = r'(\d{2,3})\s*分'
        score_matches = re.findall(score_pattern, text)
        if score_matches:
            score_info['exp_score'] = int(score_matches[0])
        
        rank_pattern = r'(\d{4,6})\s*名'
        rank_matches = re.findall(rank_pattern, text)
        if rank_matches:
            score_info['exp_rank'] = int(rank_matches[0])
        
        return score_info if score_info else None

    # 提取特殊要求
    def _extract_special_req(self, text: str) -> List[str]:
        req_map = {
            '包分配': 'PA',
            '好就业': 'HE',
            '工资高': 'HS',
            '稳定': 'ST',
            '体面': 'PR',
            '当兵': 'MI',
            '考编': 'LI',
            '公办': 'PU',
            '学费低': 'LF',
            '离家近': 'NH',
        }
        
        requirements = []
        for keyword, code in req_map.items():
            if keyword in text:
                requirements.append(code)
                logger.debug("匹配到特殊要求", extra={'keyword': keyword, 'code': code})
        return requirements

    # 评估风险承受能力
    def _assess_risk_tolerance(self, text: str) -> str:
        aggressive_keywords = ['冲刺', '冒险', '搏一搏', '冲一冲']
        conservative_keywords = ['保底', '稳妥', '稳一点', '保险']
        
        ag_count = sum(1 for kw in aggressive_keywords if kw in text)
        co_count = sum(1 for kw in conservative_keywords if kw in text)
        result = 'AG' if ag_count > co_count else 'CO' if co_count > ag_count else 'BA'
        logger.debug("风险承受能力评估完成", extra={'aggressive_count': ag_count, 'conservative_count': co_count, 'result': result})
        return result

    def _extract_exam_category(self, text: str, admission_year: int) -> Optional[Dict]:
        """
        提取考试类型和考生类别（根据招生年份使用对应的类别映射）
        
        Args:
            text: 原始文本
            admission_year: 招生年份
        """
        exam_category = None
        
        # 判断考试类型
        exam_type = 'GK'  # 默认普通高考
        if any(kw in text for kw in ['高职分类', '分类考试', '单招', '职教高考']):
            exam_type = 'VE'
        
        # 提取考生类别
        category = None
        match_level = None
        confidence = 0.0
        
        # 优先匹配高考选科
        if '物理' in text and ('组' in text or '类' in text):
            category = 'WL'
            match_level = 'EX'
            confidence = 0.95
        elif '历史' in text and ('组' in text or '类' in text):
            category = 'LS'
            match_level = 'EX'
            confidence = 0.95
        
        # 如果没有明确选科，尝试匹配高职类别（根据年份选择合适的映射）
        if not category and exam_type == 'VE':
            # 根据年份获取对应的类别映射
            year_specific_map = self._get_candidate_type_map_for_year(admission_year)
            
            for code, keywords in year_specific_map.items():
                for keyword in keywords:
                    if keyword in text:
                        category = code
                        match_level = 'KY'
                        confidence = 0.75
                        break
                if category:
                    break

        if category:
            exam_category = {
                'type': exam_type,
                'category': category,
                'lvl': match_level,
                'conf': confidence,
                'admission_year': admission_year,
                'map_version': 'before_2027' if admission_year <= 2026 else 'after_2027'
            }
            logger.debug("考试类别识别完成", extra=exam_category)
        else:
            logger.debug("未识别到明确考试类别", extra={'exam_type': exam_type, 'text_contains_ve': exam_type == 'VE'})
        return exam_category

    # 提取约束条件
    def _extract_constraint_req(self, text: str) -> Dict:
        constraint = {
            'tuition_pref': 'NA',  # NA(无要求)/LF(低学费)/HT(高学费也可)
            'tuition_max': None,   # 可接受最高学费
            'target_region_only': False  # 是否只考虑定向地区
        }
        
        # 学费偏好识别
        if any(kw in text for kw in ['学费低', '学费便宜', '收费低', '便宜']):
            constraint['tuition_pref'] = 'LF'
        elif any(kw in text for kw in ['学费高也能接受', '不在乎学费', '学费无所谓']):
            constraint['tuition_pref'] = 'HT'
        
        # 提取具体学费数值
        tuition_pattern = r'学费 [^\d]*(\d+)\s*元'
        tuition_match = re.search(tuition_pattern, text)
        if tuition_match:
            constraint['tuition_max'] = int(tuition_match.group(1))
            constraint['tuition_pref'] = 'LF'
        
        # 定向地区识别
        if any(kw in text for kw in ['定向', '面向', '指定地区', '特定地区']):
            constraint['target_region_only'] = True

        logger.debug("约束条件提取完成", extra=constraint)
        return constraint

    # 保存到 StudentProfile
    def _save_to_profile(self, student_id: int, text: str, preferences: Dict, admission_year: int = None):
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

            action = "创建" if created else "更新"
            logger.info(f"学生档案已{action}", extra={'student_id': student_id, 'action': action})
        except Student.DoesNotExist:
            logger.warning("尝试分析不存在的学生", extra={'student_id': student_id})
            raise ValueError(f"学生 {student_id} 不存在")
        except Exception as e:
            logger.error("保存学生档案失败", exc_info=True, extra={'student_id': student_id})
            raise RuntimeError(f"保存失败：{e}")