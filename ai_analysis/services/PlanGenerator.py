from common.utils.CacheManager import CacheManager
from django.conf import settings
from scipy.optimize import linear_sum_assignment
from core_data.models import AdmissionMajorCode, AdmissionData
from workflow.services.PlanExportService import DISPLAY_NAME_FALLBACK  # DATA-6c：姓名兜底单点，禁在本模块另写字面量
from .GradientCalculator import GradientCalculator
from .ScoreRankConverter import ScoreRankConverter
from .GradientPredictor import GradientPredictor
import numpy as np
import hashlib
import logging

logger = logging.getLogger(__name__)

class HungarianPlanGenerator:
    """
    基于匈牙利算法的志愿方案生成器
    
    核心功能：
    1. 构建代价矩阵（综合录取概率、地域偏好、专业匹配度）
    2. 使用匈牙利算法求解最优分配
    3. 生成冲稳保梯度方案
    
    志愿数量配置：
    - 福建普通高考专科批：40 个志愿
    - 福建高职分类考试：30 个志愿
    """
    # 志愿数量配置
    VOLUNTEER_SLOTS = {
        'GK': 40,  # 普通高考
        'VE': 30,  # 高职分类考试
    }
    
    def __init__(self):
        self.predictor = GradientPredictor()
        
        # 风险偏好权重配置
        self.risk_weights = {
            'aggressive': {  # 冲刺型：更多冲刺院校
                'rush_weight': 0.6,
                'stable_weight': 0.3,
                'safe_weight': 0.1,
            },
            'balanced': {  # 稳健型：均衡分布
                'rush_weight': 0.3,
                'stable_weight': 0.5,
                'safe_weight': 0.2,
            },
            'conservative': {  # 保守型：更多保底院校
                'rush_weight': 0.2,
                'stable_weight': 0.3,
                'safe_weight': 0.5,
            }
        }
        
        logger.info("HungarianPlanGenerator 初始化完成", extra={
            'volunteer_slots': self.VOLUNTEER_SLOTS,
            'risk_profiles': list(self.risk_weights.keys())
        })

    def generate_optimal_plan(self, student, risk_preference='balanced', gradient_params=None):
        """
        生成最优志愿方案

        Args:
            student: Student 对象
            risk_preference: 风险偏好 ('aggressive', 'balanced', 'conservative')
            gradient_params: 【M3-8/BC-3】定档参数注入（前端界面上发，优先级 入参>已保存配置>settings 默认）；
                             缺省行为与不注入完全一致

        Returns:
            dict: {
                'optimal_plan': [...], 'gradient_distribution': {...},
                'total_slots': int,
                'ungraded_count': int, 'gradient_params_effective': {...}|None
            }
        """
        logger.info("开始生成最优志愿方案", extra={
            'student_id': student.id,
            'risk_preference': risk_preference,
            'exam_type': student.exam_type,
            'admission_year': student.admission_year,
            'params_injected': bool(gradient_params)
        })

        # 尝试从缓存获取（注入参数参与键计算，不同参数不串档）
        cache_key = self._generate_cache_key(student.id, risk_preference, gradient_params)
        cached_result = CacheManager.get(cache_key)
        if cached_result:
            logger.info("缓存命中，返回缓存结果", extra={'cache_key': cache_key})
            return cached_result

        # 获取考生成绩和位次
        student_score = float(student.score) if student.score else None
        student_rank = int(student.rank) if student.rank else None

        # 高职分类考试允许只有分数没有位次，普通高考必须两者都有
        if not student_score:
            logger.warning("考生分数缺失", extra={'student_id': student.id})
            raise ValueError("考生成绩缺失，无法生成方案")

        if student.exam_type == 'GK' and not student_rank:
            # 注：M3-8 内核已支持"无位次有分数"经一分一段表换算；
            # 本入口的历史前置校验保持不动（超范围不收口），如需放开另立任务。
            logger.warning("普通高考考生位次缺失", extra={'student_id': student.id})
            raise ValueError("普通高考考生位次缺失，无法生成方案")

        # 获取考生偏好（从档案中）
        preferences = self._get_student_preferences(student)
        logger.debug("获取到考生偏好", extra={'preferences_present': bool(preferences)})

        # 获取候选院校列表（M4-3-OC-1：分数带预筛需要 risk ⇒ 透传 risk_preference，本函数已有该参数）
        candidate_majors = self._get_candidate_majors(student, preferences,
                                                       risk_preference=risk_preference)
        logger.info("完成候选专业筛选", extra={'candidate_count': len(candidate_majors)})

        if len(candidate_majors) == 0:
            logger.warning("未找到符合条件的招生专业", extra={'student_id': student.id})
            raise ValueError("未找到符合条件的招生专业")

        # 一次预测：梯度(分差内核)/Δ/生效参数留痕
        gradients, gaps, effective_params = self._predict_all_gradients(
            student, candidate_majors, gradient_params)
        logger.info("完成所有候选专业档位计算", extra={'predicted_count': len(gradients)})

        # 构建代价矩阵（分差口径）
        cost_matrix = self._build_cost_matrix(
            student,
            candidate_majors,
            gradients,
            gaps,
            preferences,
            risk_preference,
            (effective_params or {}).get('gap_ranges_used'),
        )
        logger.debug("代价矩阵构建完成", extra={'matrix_shape': cost_matrix.shape})

        # 匈牙利算法求解
        optimal_assignment = self._solve_hungarian(cost_matrix)
        logger.debug("匈牙利算法求解完成", extra={'assignment_size': len(optimal_assignment[0])})

        # 生成方案结果
        result = self._generate_result(
            student,
            candidate_majors,
            gradients,
            gaps,
            optimal_assignment,
            risk_preference,
            effective_params,
        )
        logger.info("志愿方案生成成功", extra={
            'plan_size': len(result['optimal_plan'])
        })

        # 缓存结果
        timeout = settings.CACHE_TIMEOUT.get('ai_analysis', 7200)
        CacheManager.set(cache_key, result, timeout=timeout)
        logger.debug("志愿方案已写入缓存", extra={'cache_key': cache_key, 'timeout': timeout})

        return result
        return result
    
    def get_all_reference_data(self, student, gradient_params=None):
        """
        生成适合某学生的所有可参考数据
        
        功能：为考生筛选所有符合条件的招生专业，并提供完整的参考信息
        
        Args:
            student: Student 对象
            
        Returns:
            list: 所有可参考的专业数据列表，每项包含：
                - 志愿号（建议排序）
                - 院校代码（招生当年）
                - 院校名称（招生当年）
                - 所在省份
                - 城市类别
                - 办学性质
                - 考生类别
                - 专业类别
                - 专业代码（招生当年）
                - 专业名称
                - 计划人数（招生当年）
                - 计划人数、最高分、最低分、平均分、投档位次（近三年）
                - 参考位次（招生当年）
                - 收费标准（招生当年）
                - 备注（招生当年）
                - 录取概率预测
        """
        logger.info("开始获取全部参考数据", extra={
            'student_id': student.id,
            'exam_type': student.exam_type,
            'admission_year': student.admission_year
        })

        # 尝试从缓存获取
        cache_key = self._generate_reference_cache_key(student.id, gradient_params)
        cached_data = CacheManager.get(cache_key)
        if cached_data:
            logger.info("参考数据缓存命中", extra={'cache_key': cache_key})
            return cached_data

        # 获取考生偏好
        preferences = self._get_student_preferences(student)
        logger.debug("获取到考生偏好", extra={'preferences_present': bool(preferences)})

        # 获取所有候选专业
        # M4-3-OC-1：本方法无 risk 参数 ⇒ _get_candidate_majors 走 candidate_window.default_risk
        # （R3 已知差异：参考数据展示带宽与方案生成带宽可能不一致，🔴 不为此改 get_all_reference_data 签名）
        candidate_majors = self._get_candidate_majors(student, preferences)
        logger.info("完成候选专业筛选", extra={'candidate_count': len(candidate_majors)})

        if len(candidate_majors) == 0:
            logger.warning("无符合条件的候选专业", extra={'student_id': student.id})
            return []

        # 一次预测：梯度(分差内核)/Δ/生效参数留痕
        gradients, gaps, _effective = self._predict_all_gradients(
            student, candidate_majors, gradient_params)
        logger.info("完成所有候选专业档位计算", extra={'predicted_count': len(gradients)})

        # 构建完整的参考数据
        reference_data = []
        processed_count = 0
        failed_count = 0

        for major in candidate_majors:
            try:
                # 获取院校信息
                university = major.admission_code.university
                
                # 获取招生数据（AdmissionData）
                admission_data = AdmissionData.objects.filter(
                    admission_major=major
                ).first()
                
                # 构建参考数据项
                item = {
                    # 基础信息
                    'admission_major_id': int(major.id),
                    'admission_code': str(major.admission_code.project_code),  # 院校代码
                    'university_name': str(university.name),  # 院校名称
                    'province': str(university.region),  # 所在省份
                    'city': str(university.city),  # 所在城市
                    'city_type': str(university.city_type),  # 城市类别
                    'school_nature': str(university.school_nature),  # 办学性质
                    
                    # 考生类别和专业类别
                    'candidate_type': str(major.candidate_type),
                    'candidate_type_display': str(major.get_candidate_type_display()),
                    'major_category': str(major.major.major_category) if major.major else None,  # 专业大类
                    'major_subcategory': str(major.major.sub_category) if major.major else None,  # 专业小类
                    
                    # 专业代码和名称
                    'major_code': str(f"{major.admission_code.project_code}{major.major_code}"),  # 完整专业代码
                    'major_name': str(major.major.major_name) if major.major else (str(major.major_direction) if major.major_direction else None),  # 专业名称（🔴 DATA-6a：major 与 major_direction 双空 ⇒ 落 None 对象，禁字符串 'None'）
                    'major_direction': str(major.major_direction) if major.major_direction else None,  # 专业方向
                    
                    # 招生计划
                    'planned_enrollment': int(admission_data.planned_enrollment) if admission_data and admission_data.planned_enrollment else None,
                    
                    # 历年录取数据（近三年）
                    'historical_data': self._get_historical_data(major),
                    
                    # 当年参考数据
                    'reference_rank': int(admission_data.admission_rank) if admission_data and admission_data.admission_rank else None,  # 参考位次
                    'tuition_fee': self._parse_tuition_fee(admission_data.tuition_fee) if admission_data else None,  # 收费标准
                    'remarks': str(admission_data.remarks) if admission_data and admission_data.remarks else None,  # 备注
                    
                    # M3-8 分差档位与代表分差
                    'gradient': gradients.get(major.id),
                    'gradient_label': self._get_gradient_chinese_label(gradients.get(major.id)),
                    'score_gap': gaps.get(major.id),
                }
                
                reference_data.append(item)
                processed_count += 1
                
            except Exception as e:
                logger.error("构建单个参考数据项失败", exc_info=True, extra={
                    'student_id': student.id,
                    'major_id': major.id
                })
                failed_count += 1

        logger.debug("参考数据构建完成", extra={
            'total_processed': processed_count,
            'failed_count': failed_count,
            'final_count': len(reference_data)
        })

        # 按代表分差 Δ 降序排序（未定档 score_gap=None 一律排尾；Δ 可负，显式判 None 不用 `or 0.0`）
        reference_data.sort(
            key=lambda x: (x['score_gap'] is not None,
                           x['score_gap'] if x['score_gap'] is not None else 0.0),
            reverse=True,
        )

        # 添加序号
        for i, item in enumerate(reference_data, 1):
            item['index'] = i

        # 缓存结果
        timeout = settings.CACHE_TIMEOUT.get('ai_analysis', 7200)
        CacheManager.set(cache_key, reference_data, timeout=timeout)
        logger.debug("参考数据已写入缓存", extra={'cache_key': cache_key, 'data_count': len(reference_data), 'timeout': timeout})

        return reference_data

    # 获取近三年录取数据
    def _get_historical_data(self, major):
        """
        查询该专业近三年的招生数据

        Args:
            major: AdmissionMajorCode 对象

        Returns:
            list: 包含近三年录取数据的列表，每个元素包含：
                - year: 年份
                - planned_enrollment: 计划人数
                - highest_score: 最高分
                - lowest_score: 最低分
                - average_score: 平均分
                - admission_rank: 投档位次
        """
        logger.debug("开始查询近三年录取数据", extra={
            'major_id': major.id,
            'major_name': getattr(major.major, 'major_name', '未知专业')
        })

        historical_records = AdmissionData.objects.filter(
            admission_major=major
        ).order_by('-admission_major__admission_code__admission_year')[:3]

        data = []
        for record in historical_records:
            item = {
                'year': int(record.admission_major.admission_code.admission_year),
                'planned_enrollment': int(record.planned_enrollment) if record.planned_enrollment else None,
                'highest_score': float(record.highest_score) if record.highest_score else None,
                'lowest_score': float(record.lowest_score) if record.lowest_score else None,
                'average_score': float(record.average_score) if record.average_score else None,
                'admission_rank': int(record.admission_rank) if record.admission_rank else None,
            }
            data.append(item)

        logger.info("近三年录取数据查询完成", extra={'record_count': len(data), 'major_id': major.id})
        return data

    # 获取城市类别标签
    def _get_city_type_label(self, city_type):
        CITY_TYPE_MAP = {
            'FT': '一线城市',
            'NF': '新一线城市',
            'ST': '二线城市',
            'TT': '三线城市',
            'FO': '四线城市',
            'FI': '五线城市',
        }
        label = CITY_TYPE_MAP.get(city_type, '未知')
        logger.debug("获取城市类别标签", extra={'city_type': city_type, 'label': label})
        return label

    # 获取办学性质标签
    def _get_school_nature_label(self, school_nature):
        SCHOOL_NATURE_MAP = {
            'PU': '公办',
            'PR': '民办',
            'SF': '中外合作',
            'HM': '港澳合作',
            'OB': '境外分校',
        }
        label = SCHOOL_NATURE_MAP.get(school_nature, '未知')
        logger.debug("获取办学性质标签", extra={'school_nature': school_nature, 'label': label})
        return label

    # 获取学生量化偏好
    def _get_student_preferences(self, student):
        try:
            profile = student.profile
            preferences = profile.preferences if profile else {}
            logger.debug("成功获取考生偏好信息", extra={'student_id': student.id, 'has_preferences': bool(preferences)})
            return preferences
        except Exception as e:
            logger.warning("获取考生偏好失败", exc_info=True, extra={'student_id': student.id})
            return {}

    # ---------- M4-GAP-1：等位分口径工具 ----------
    @staticmethod
    def _student_year(student):
        """考生报考年（int | None）。🔴 `year` 的唯一语义＝报考年，不是候选录取年。"""
        return GradientCalculator._to_int(getattr(student, "admission_year", None))

    def _resolve_student_rank(self, student):
        """词 §2 ①：档案位次优先；缺失才经**报考年**一分一段表换算；两者都取不到 ⇒ (None, "none")。

        返回 (R, rank_source)，rank_source ∈ archive|converted|none——供日志与「降级」对账。
        """
        R = GradientCalculator.parse_rank(getattr(student, "rank", None))
        if R is not None:
            return R, "archive"
        year = self._student_year(student)
        score = GradientCalculator._parse_score(getattr(student, "score", None))
        if year is not None and score is not None:
            r2 = ScoreRankConverter.score_to_rank(int(score), student.exam_type,
                                                 student.candidate_type, year)
            if r2 is not None:
                return r2, "converted"
        return None, "none"

    def _eq_for_record(self, R, student, t, gap_mode, student_score):
        """🔴 词 §6：窗口侧「取等位分的那一行」只在这里（与内核 `_eq_for_year` 同一开关同一判定）。

        `raw` ⇒ 原始分；`eq` ⇒ 位次经**该条录取记录自身年份** t 的表换算；任何取不到 ⇒ None，
        由调用方逐条降级裸分差——🔴 不抛错、不丢候选（VE 全走这条，BC-1/CF-1）。
        """
        if gap_mode == "raw":
            return student_score
        if R is None or t is None:
            return None
        return ScoreRankConverter.rank_to_score(R, student.exam_type,
                                               student.candidate_type, int(t))

    def _get_candidate_majors(self, student, preferences, risk_preference=None):
        """
        筛选候选招生专业（M4-3-OC-1：候选窗口分数带预筛）

        过滤链顺序（🔴 词 §3.2，不可调整）：
          ① 年/考试类型/考生类别（原样）
          ② 地域偏好 region__in（原样，在预筛之前）
          ③ 分数带预筛 + 按 |Δ| 升序（M4-3-OC-1 引入；🔴 Δ 口径自 M4-GAP-1 起＝**等位分差**
             E(t) − 院校线；位次取不到或目标年无表 ⇒ 逐条降级裸分差，🔴 不抛错、不丢候选）
          ④ 截断 [:max_limit]。🔴 M4-3-OC-3（2026-10-23 决策）后 `max_limit` ≥ 池大小 ⇒ **实际不截断**，
             `limit` 退化为「池子异常膨胀时的兜底闸」，不再是容量限制（红线 6 已解除）

        🔴 数学恒等（VERIFY-45，勿再误读 N 的语义）：
          「带内优先(|Δ|≤N) ＋ 带外按 |Δ| 兜底补足」≡「全池按 |Δ| 升序取前 max_limit」
          ——兜底本身就是 |Δ| 升序，而带内恰是 |Δ| 最小的一段，两段拼接＝按 |Δ| 排序。
          所以 mode='soft' 时 N **不影响窗口内容**，只影响带内/带外标记与日志（设计意图，不是 bug）；
          mode='hard'  时 N 才真正起作用，其语义是**缩小窗口**（N 小→窗口小→快，但天花板降）。

        🔴 为什么两步法而不是 SQL annotate(Abs(Cast(...)))（词 §3.2 三条硬理由）：
          1. AdmissionData.lowest_score 是 CharField（AdmissionDataModel.py:28），CAST 依赖数据
             形态，一旦出现 2 位艺术类综合分/4 位即静默错乱（DATA-9-OC-1/VERIFY-19 同类病）；
          2. 该列 614 条 NULL（另有空串），MySQL ORDER BY 里 NULL 排最前 ⇒ 窗口会被无分专业占满；
          3. 两步法排序逻辑与 PM 探针 probe_m43oc1_strategy_v3_20261022.py 逐字一致 ⇒ 验收可复现
             （VERIFY-23 打桩同源原则）。
        """
        logger.info("开始筛选候选专业", extra={
            'student_id': student.id,
            'exam_type': student.exam_type,
            'candidate_type': student.candidate_type,
            'has_preferences': bool(preferences)
        })

        # ① 基础过滤：考试类型和年份
        queryset = AdmissionMajorCode.objects.filter(
            admission_code__exam_type=student.exam_type,
            admission_code__admission_year=student.admission_year,
            candidate_type=student.candidate_type
        )

        # ② 地域偏好过滤
        if preferences.get('preferred_regions'):
            preferred_provinces = preferences['preferred_regions'].get('provinces', [])
            if preferred_provinces:
                logger.debug("应用地域偏好过滤", extra={'provinces': preferred_provinces})
                queryset = queryset.filter(
                    admission_code__university__region__in=preferred_provinces
                )

        # ③④ 分数带预筛 + |Δ| 排序 + 截断（M4-3-OC-1）
        cfg = settings.AI_ANALYSIS_CONFIG.get('candidate_window') or {}
        max_limit = (cfg.get('limit_by_exam') or {'GK': 500, 'VE': 200}).get(
            student.exam_type, 200)   # M4-3-OC-3 起改为「事实不截断」（GK 3400/VE 1300）；
                                     # 红线 6 已由 Lzy 2026-10-23 决策解除，limit 现为兜底闸
        queryset = queryset.select_related(
            'admission_code',
            'admission_code__university',
            'major'
        )

        if not cfg.get('enabled', True) or not student.score:
            # 配置关闭 / 考生无分数 ⇒ 回落旧行为（无排序截断），保证开关可回退
            result = list(queryset[:max_limit])
            logger.info("候选专业筛选完成", extra={'result_count': len(result),
                                                  'max_limit': max_limit, 'prescreen': 'disabled'})
            return result

        pool_ids = list(queryset.values_list('id', flat=True))   # GK≈3400 / VE≈1200，量可控
        student_score = float(student.score)

        # 第 2 步（M4-GAP-1）：一次查出最低分＋该记录自身录取年，Python 侧算带符号 Δ
        # Δ = 等效分 E(t) − 院校该专业最接近的最低分；E(t)=位次 R 经 t 年一分一段表换算（词 §2）
        #     🔴 t 必须是该条录取记录自身的 admission_year（不得用候选主体年份代替）
        #     降级：R 取不到 / 该年无表（VE 全部年份，BC-1）⇒ 该条退回裸分差，候选一个不丢
        # 🔴 「同 major 多条取 |Δ| 最小者」语义不变（M4-3-OC-1 的确定性排序依赖它）
        R, rank_source = self._resolve_student_rank(student)
        gap_mode = GradientCalculator.gap_mode_flag()
        delta = {}
        eq_rows = raw_rows = 0
        eq_memo = {}                     # {年份: E(t)}——R 固定后 E 只随年份变，避免 3400 行重复扫表
        for mid, raw, rec_year in (AdmissionData.objects
                                   .filter(admission_major_id__in=pool_ids)
                                   .values_list('admission_major_id', 'lowest_score',
                                                'admission_major__admission_code__admission_year')
                                   .iterator()):
            v = GradientCalculator._parse_score(raw)   # 复用同款口径（词 §3.2）
            if v is None or v <= 0:                    # 空串/None/非数字/≤0 一律视为无分（红线 2）
                continue
            ty = GradientCalculator._to_int(rec_year)
            if ty not in eq_memo:
                eq_memo[ty] = self._eq_for_record(R, student, ty, gap_mode, student_score)
            eq = eq_memo[ty]
            if eq is None:                             # 逐条降级（词 §2 ②）
                d = student_score - v
                raw_rows += 1
            else:
                d = eq - v
                # 计数如实：开关回退时 eq 就是原始分，记进 raw_rows，别让 eq_rows 虚高
                if gap_mode == 'eq':
                    eq_rows += 1
                else:
                    raw_rows += 1
            if mid not in delta or abs(d) < abs(delta[mid]):
                delta[mid] = d

        # 排序键 (|Δ|, id)：有分者在前、无分者一律最后（float('inf')），id 消歧 ⇒ 逐位可复现（§4.2）
        ordered = sorted(pool_ids,
                         key=lambda m: (abs(delta[m]) if m in delta else float('inf'), m))

        mode = cfg.get('mode', 'soft')
        band = cfg.get('band_by_risk') or {}
        default_risk = cfg.get('default_risk', 'balanced')
        # risk=None / 未知档 ⇒ 走 default_risk（词 §3.2 签名语义：向后兼容旧调用不传 risk 也能跑）
        N = band.get(risk_preference if risk_preference in band else default_risk)
        inband_all = [m for m in ordered if m in delta and abs(delta[m]) <= N] if N is not None else []
        if N is None:                                  # 配置残缺（band 空）⇒ 不预筛，按 |Δ| 排序截断
            chosen = ordered[:max_limit]
        elif mode == 'hard':
            # hard：只留带内、不兜底。窗口可能 < max_limit 甚至为空——正常（N 起作用＝缩小窗口）
            chosen = inband_all[:max_limit]
        else:
            # soft：带内优先＋按 |Δ| 兜底 ⇒ ≡ 纯 |Δ| 排序（VERIFY-45）。
            # 红线 4：带内为 0 也必须能兜底出满窗口（C10 型：N=20 时带内仅 38 条）
            chosen = inband_all[:max_limit]
            if len(chosen) < max_limit:
                chosen_set = set(chosen)
                chosen += [m for m in ordered if m not in chosen_set][:max_limit - len(chosen)]

        # 🔴 红线 3：顺序必须按 chosen 回填（dict 映射），不得直接用 filter(id__in=...) 的返回顺序
        objs = {o.id: o for o in queryset.filter(id__in=chosen)}
        result = [objs[m] for m in chosen if m in objs]

        wd = [delta[m] for m in chosen if m in delta]
        logger.info("候选窗口分数带预筛", extra={
            'student_id': student.id, 'risk': risk_preference, 'mode': mode, 'N': N,
            'pool_total': len(pool_ids), 'with_score': len(delta), 'inband': len(inband_all),
            'fallback_used': max(0, max_limit - len(inband_all)), 'window_size': len(result),
            'window_delta_range': [min(wd), max(wd)] if wd else None,
            # M4-GAP-1 §3.5：口径留痕——gap_mode 供对账，rank/rank_year 证明换算起点
            'gap_mode': 'eq' if (gap_mode == 'eq' and eq_rows) else 'raw',
            'gap_switch': gap_mode, 'rank': R, 'rank_source': rank_source,
            'rank_year': self._student_year(student),
            'eq_rows': eq_rows, 'raw_rows': raw_rows,
        })
        logger.info("候选专业筛选完成", extra={'result_count': len(result), 'max_limit': max_limit})
        return result

    def _predict_all_gradients(self, student, candidate_majors, gradient_params=None):
        """
        批量计算所有候选专业的档位与分差（M3-8）

        Returns:
            tuple: (gradients, gaps, effective_params)
        """
        logger.info("开始批量录取档位计算", extra={
            'student_id': student.id,
            'candidate_count': len(candidate_majors)
        })

        gradients, gaps = {}, {}
        effective_params = None
        success_count = fail_count = 0

        # 🔴 M4-GAP-1 §3.1：predict 的 year 语义＝「考生报考年」。不传 ⇒ GradientPredictor 回落成
        # 候选录取年（错一年 ⇒ 等位分静默退化为裸分差 ＋ 跳过最新一年录取线，词 §1.2 三连后果）。
        # 取不到报考年 ⇒ 传 None，交内核 §3.2 的回落分支（那里会告警，不再静默）。
        student_year = self._student_year(student)

        for major in candidate_majors:
            try:
                pred_result = self.predictor.predict(student, major, year=student_year,
                                                     gradient_params=gradient_params)
                gradients[major.id] = pred_result.get('gradient')
                sg = pred_result.get('score_gap') or {}
                gaps[major.id] = sg.get('gap_rep')
                if effective_params is None and pred_result.get('method') == 'score_gap':
                    effective_params = {
                        'param_source': sg.get('param_source'),
                        'gap_ranges_used': sg.get('gap_ranges_used'),
                        'lookback_years_used': sg.get('lookback_years_used'),
                        'aggregate': sg.get('aggregate'),
                    }
                success_count += 1
            except Exception as e:
                logger.warning("单个专业档位计算失败", exc_info=True, extra={
                    'student_id': student.id,
                    'major_id': major.id,
                    'major_name': getattr(getattr(major, 'major', None), 'major_name', '未知')
                })
                gradients[major.id] = None
                gaps[major.id] = None
                fail_count += 1

        logger.info("批量档位计算完成", extra={
            'success_count': success_count,
            'fail_count': fail_count,
            'total_count': len(candidate_majors)
        })
        return gradients, gaps, effective_params

    def _build_cost_matrix(self, student, candidate_majors, gradients, gaps,
                           preferences, risk_preference, effective_gap_ranges=None):
        """
        构建代价矩阵（M3-8 口径：梯度适配度使用分差 fit）

        代价 = 1 - (梯度适配 × 0.6 + 地域匹配 × 0.2 + 专业匹配 × 0.2)
        """
        logger.debug("开始构建代价矩阵", extra={
            'student_id': student.id,
            'candidate_count': len(candidate_majors),
            'risk_preference': risk_preference
        })

        num_candidates = len(candidate_majors)
        num_slots = self.VOLUNTEER_SLOTS.get(student.exam_type, 30)

        # 成本矩阵维度：volunteers × candidates
        cost_matrix = np.zeros((num_slots, num_candidates))

        # 获取风险权重
        weights = self.risk_weights.get(risk_preference, self.risk_weights['balanced'])

        for i in range(num_slots):
            for j, major in enumerate(candidate_majors):
                # 该志愿位置的梯度类型（目标档位）
                target_band = self._assign_gradient(i, num_slots, weights)

                # 梯度适配度（分差口径，M3-8/Q9）
                gradient_fit = self._calculate_gradient_fit(
                    gaps.get(major.id), gradients.get(major.id), target_band, effective_gap_ranges
                )

                # 地域匹配度
                region_fit = self._calculate_region_fit(major, preferences)

                # 专业匹配度
                major_fit = self._calculate_major_fit(major, preferences)

                # 综合得分（加权求和）
                total_score = (
                    gradient_fit * 0.6 +
                    region_fit * 0.2 +
                    major_fit * 0.2
                )

                # 代价 = 1 - 得分
                cost_matrix[i, j] = 1.0 - total_score

        logger.info("代价矩阵构建完成", extra={'matrix_shape': cost_matrix.shape})
        return cost_matrix

    # 为每个志愿位置分配梯度类型
    def _assign_gradient(self, slot_index, total_slots, weights):
        position_ratio = slot_index / total_slots

        # 根据风险偏好调整梯度分布
        if position_ratio < weights['rush_weight']:
            logger.debug("分配冲刺梯度", extra={'slot_index': slot_index, 'position_ratio': position_ratio})
            return 'rush'
        elif position_ratio < weights['rush_weight'] + weights['stable_weight']:
            logger.debug("分配稳妥梯度", extra={'slot_index': slot_index, 'position_ratio': position_ratio})
            return 'stable'
        else:
            logger.debug("分配保底梯度", extra={'slot_index': slot_index, 'position_ratio': position_ratio})
            return 'safe'

    # 计算概率与梯度的适配度
    # 计算梯度适配度（M3-8：分差口径——Δ 与目标档位区间的距离；不再用概率阈值）
    def _calculate_gradient_fit(self, gap, gradient, target_band, gap_ranges=None):
        """
        Args:
            gap: 该专业代表分差Δ（可 None）
            gradient: 内核判定档位（可 None=未定档）
            target_band: 志愿位目标档位（rush/stable/safe）
            gap_ranges: 生效分差区间（来自参数留痕；None 时按档位一致与否粗判）
        距离衰减常数 50 分（超出档位 50 分拟合度归 0）——属代价矩阵形状参数，
        非定档区间（区间不写死纪律仅约束档位区间，见 BC-3）；待业务校准（TD-G1 一并评估）。
        """
        if gradient is None:
            return 0.5  # 未定档（如 VE 人工）：中性
        if gradient == target_band:
            return 1.0
        if gap is None or not gap_ranges:
            return 0.3  # 异档但无距离信息：低分
        band = gap_ranges.get(target_band) or {}
        lo, hi = band.get('min'), band.get('max')
        if target_band == 'rush':
            dist = 0.0 if (hi is not None and gap < hi) else (abs(gap - hi) if hi is not None else 0.0)
        elif target_band == 'safe':
            dist = 0.0 if (lo is not None and gap >= lo) else (abs(gap - lo) if lo is not None else 0.0)
        else:  # stable
            if lo is not None and hi is not None and lo <= gap < hi:
                dist = 0.0
            else:
                cands = [d for d in ((abs(gap - lo) if lo is not None else None),
                                     (abs(hi - gap) if hi is not None else None)) if d is not None]
                dist = min(cands) if cands else 0.0
        fit = round(max(0.0, 1.0 - dist / 50.0), 4)
        logger.debug("计算梯度适配度（分差口径）", extra={
            'gap': gap, 'gradient': gradient, 'target_band': target_band,
            'distance': dist, 'fit_score': fit
        })
        return fit

    # 计算地域匹配度
    def _calculate_region_fit(self, major, preferences):
        if not preferences.get('preferred_regions'):
            logger.debug("无地域偏好，使用默认匹配度", extra={'default_score': 0.5})
            return 0.5  # 无偏好则给中等分数

        preferred_provinces = preferences['preferred_regions'].get('provinces', [])
        if not preferred_provinces:
            logger.debug("无具体省份偏好，使用默认匹配度", extra={'default_score': 0.5})
            return 0.5

        university_province = getattr(major.admission_code.university, 'region', None)
        match = university_province in preferred_provinces
        score = 1.0 if match else 0.0

        logger.debug("地域匹配度计算", extra={
            'university_province': university_province,
            'preferred_provinces': preferred_provinces,
            'match': match,
            'score': score
        })
        return score

    # 计算专业匹配度
    def _calculate_major_fit(self, major, preferences):
        if not preferences.get('preferred_categories'):
            logger.debug("无专业类别偏好，使用默认匹配度", extra={'default_score': 0.5})
            return 0.5

        # TODO: 实现更精细的专业匹配逻辑
        logger.debug("专业匹配度计算（基础）", extra={'default_score': 0.5})
        return 0.5

    def _solve_hungarian(self, cost_matrix):
        """
        使用匈牙利算法求解最优分配
        
        Returns:
            tuple: (row_indices, col_indices) 最优分配的行列索引
        """
        logger.info("开始求解匈牙利算法", extra={'cost_matrix_shape': cost_matrix.shape})

        row_ind, col_ind = linear_sum_assignment(cost_matrix)

        logger.info("匈牙利算法求解完成", extra={
            'assignment_size': len(row_ind),
            'total_cost': cost_matrix[row_ind, col_ind].sum()
        })
        return row_ind, col_ind

    # 生成最终方案结果
    def _generate_result(self, student, candidate_majors, gradients, gaps,
                         assignment, risk_preference, effective_params=None):
        """
        生成最终志愿方案结果（M3-8：梯度/分差来自等效分分差内核）
        """
        logger.info("开始生成最终方案结果", extra={
            'student_id': student.id,
            'assignment_size': len(assignment[0]),
            'risk_preference': risk_preference
        })

        row_ind, col_ind = assignment
        optimal_plan = []
        gradient_counts = {'rush': 0, 'stable': 0, 'safe': 0}
        ungraded_count = 0

        for i, j in zip(row_ind, col_ind):
            major = candidate_majors[j]
            gradient = gradients.get(major.id)   # 内核档位；None=未定档（VE人工/数据不足）

            if gradient in gradient_counts:
                gradient_counts[gradient] += 1
            else:
                ungraded_count += 1

            # 构建志愿项（完整版）
            university = major.admission_code.university
            admission_data = AdmissionData.objects.filter(admission_major=major).first()

            plan_item = {
                'volunteer_index': int(i) + 1,  # 志愿序号（从 1 开始，转换为 Python int）

                # 院校信息
                'admission_code': str(major.admission_code.project_code),
                'university_name': str(university.name),
                'province': str(university.region),
                'city': str(university.city),
                'city_type': self._get_city_type_label(university.city_type),
                'school_nature': self._get_school_nature_label(university.school_nature),

                # 专业信息
                'candidate_type': str(major.candidate_type),
                'candidate_type_display': str(major.get_candidate_type_display()),
                'major_category': str(major.major.major_category) if major.major else None,
                'major_code': str(f"{major.admission_code.project_code}{major.major_code}"),
                'major_name': str(major.major.major_name) if major.major else (str(major.major_direction) if major.major_direction else None),  # 🔴 DATA-6a：双空 ⇒ 落 None 对象，禁字符串 'None'
                'major_direction': str(major.major_direction) if major.major_direction else None,

                # 招生计划和录取数据
                'planned_enrollment': int(admission_data.planned_enrollment) if admission_data and admission_data.planned_enrollment else None,
                'reference_rank': int(admission_data.admission_rank) if admission_data and admission_data.admission_rank else None,
                'tuition_fee': self._parse_tuition_fee(admission_data.tuition_fee) if admission_data else None,
                'remarks': str(admission_data.remarks) if admission_data and admission_data.remarks else None,

                # 预测数据（M3-8/Q9：档位与代表分差）
                'gradient': gradient,
                'gradient_label': self._get_gradient_chinese_label(gradient),
                'score_gap': gaps.get(major.id),  # 代表分差Δ（可空；供前端/审计展示）
            }

            optimal_plan.append(plan_item)

        # 按志愿序号排序
        optimal_plan.sort(key=lambda x: x['volunteer_index'])

        # 确保所有数值都是 Python 原生类型（用于 JSON 序列化）
        total_slots = len(optimal_plan)
        rush_count = int(gradient_counts['rush'])
        stable_count = int(gradient_counts['stable'])
        safe_count = int(gradient_counts['safe'])

        result = {
            'student_id': int(student.id),
            'student_name': student.name if student.name and student.name.strip() else DISPLAY_NAME_FALLBACK,  # 🔴 DATA-6c：空/纯空白⇒兜底走常量（strip 仅判空，不改写真实值，见判据 P5）；禁 str(None) 产出 'None'
            'exam_type': str(student.exam_type),
            'exam_type_display': str(student.get_exam_type_display()),
            'risk_preference': str(risk_preference),
            'optimal_plan': optimal_plan,
            'gradient_distribution': {
                'rush': {
                    'count': rush_count,
                    'label': '冲刺',
                    'percentage': round(float(rush_count) / total_slots * 100, 2) if total_slots > 0 else 0.0
                },
                'stable': {
                    'count': stable_count,
                    'label': '稳妥',
                    'percentage': round(float(stable_count) / total_slots * 100, 2) if total_slots > 0 else 0.0
                },
                'safe': {
                    'count': safe_count,
                    'label': '保底',
                    'percentage': round(float(safe_count) / total_slots * 100, 2) if total_slots > 0 else 0.0
                },
            },
            'ungraded_count': ungraded_count,  # M3-8：未定档数（VE人工定档/数据不足），计入 total_slots 不计入三档
            'total_slots': total_slots,
            'generated_at': None,  # 由视图层添加
            # BC-3 留痕：本方案生效的定档参数（可复现/可审计）；全 VE/未注入时为 None（读 settings 默认）
            'gradient_params_effective': effective_params,
        }

        logger.info("最终方案结果生成完成", extra={
            'plan_size': total_slots,
            'gradient_distribution': gradient_counts,
            'ungraded_count': ungraded_count
        })
        return result

    # 获取梯度中文标签
    def _get_gradient_chinese_label(self, gradient):
        """
        将梯度英文标签转换为中文

        Args:
            gradient: 英文梯度标签 ('rush', 'stable', 'safe')

        Returns:
            str: 中文梯度标签
        """
        labels = {
            'rush': '冲刺',
            'stable': '稳妥',
            'safe': '保底'
        }
        chinese_label = (labels.get(gradient, '未知') if gradient is not None else '未定档')
        logger.debug("转换梯度中文标签", extra={'english': gradient, 'chinese': chinese_label})
        return chinese_label

    def _parse_tuition_fee(self, tuition_value):
        """
        解析学费字段，处理非数值情况

        Args:
            tuition_value: 学费值（可能是字符串、Decimal 或 None）

        Returns:
            float 或 None: 转换后的浮点数，无法转换则返回 None
        """
        if not tuition_value:
            logger.debug("学费字段为空", extra={'input_value': tuition_value})
            return None

        try:
            fee_float = float(tuition_value)
            logger.debug("学费解析成功", extra={'input_value': tuition_value, 'parsed_value': fee_float})
            return fee_float
        except (ValueError, TypeError):
            logger.warning("学费字段解析失败", extra={'input_value': tuition_value})
            return None

    # 生成缓存键
    def _candidate_window_signature(self, risk_preference):
        """窗口策略指纹：mode:生效N档名:L{GK}/{VE}:gap{eq|raw}（OC-1 §3.4／OC-3 §3.2／GAP-1 §3.4）。

        risk 缺档/None ⇒ 落 default_risk 名。
        词卡原式：f"{cw['mode']}:{cw['band_by_risk'].get(risk, cw['default_risk'])}"。
        🔴 M4-3-OC-3：limit 必须进指纹。只改配置不改指纹 ⇒ 键不变 ⇒ 7200s TTL 内命中旧结果，
        表现为「配置改了、线上数字一动不动」，而且能正常跑完、看起来像通过。
        代价：只改 VE 也会让 GK 缓存失效——可接受（宁多失效不串档）。
        enabled=False 仍返回 'legacy'（开关可回退的性质不变）。
        """
        cw = settings.AI_ANALYSIS_CONFIG.get('candidate_window') or {}
        if not cw.get('enabled', True):
            return 'legacy'
        lim = cw.get('limit_by_exam') or {}
        # M4-3-OC-3：limit 必须进指纹，否则只改配置命中旧缓存
        lim_sig = "L%s/%s" % (lim.get('GK', 500), lim.get('VE', 200))
        # M4-GAP-1 §3.4：口径段。与 OC-3 同理——口径变了而键不变 ⇒ 7200s 内命中旧结果，
        # 而且能正常跑完、看起来像通过。段值取开关（'eq'/'raw'）；运行期逐条降级属候选级细节，
        # 只进日志（eq_rows/raw_rows），不进键——理由见报告：student_id 已在键内，
        # 位次 R 由 (考生, 表) 唯一决定，把逐条可用性塞进键会随数据漂移无谓失效。
        gap_seg = 'gapeq' if GradientCalculator.gap_mode_flag() == 'eq' else 'gapraw'
        return "%s:%s:%s:%s" % (
            cw.get('mode', 'soft'),
            (cw.get('band_by_risk') or {}).get(
                risk_preference, cw.get('default_risk', 'balanced')),
            lim_sig,
            gap_seg,
        )

    def _generate_cache_key(self, student_id, risk_preference, gradient_params=None):
        """
        生成志愿方案缓存键（M3-8/BC-3：注入参数不同必须产生不同键，避免串档）

        Args:
            student_id: 学生ID
            risk_preference: 风险偏好
            gradient_params: 定档参数注入（可选；参与键计算）

        Returns:
            str: 缓存键
        """
        import json as _json
        if gradient_params:
            params_part = _json.dumps(gradient_params, sort_keys=True, ensure_ascii=False, default=str)
        else:
            params_part = 'default'
        # M4-3-OC-1 §3.4：键必须含窗口策略指纹，否则上线后 204 条存量方案在 7200s TTL 内
        # 继续返回旧结果（表现为「改了代码但线上没变化」）。旧键自然过期，🔴 不写清理脚本
        # （禁 client.keys()，TECH_FACTS §四）。
        win_sig = self._candidate_window_signature(risk_preference)
        key_string = f"student:{student_id}:risk:{risk_preference}:gp:{params_part}:win:{win_sig}"
        key_hash = hashlib.md5(key_string.encode('utf-8')).hexdigest()
        cache_key = CacheManager.get_key('ai_analysis', 'plan', f'gen:{key_hash}')
        logger.debug("生成方案缓存键", extra={'cache_key': cache_key, 'has_injected_params': bool(gradient_params)})
        return cache_key

    # 生成参考数据缓存键
    def _generate_reference_cache_key(self, student_id, gradient_params=None):
        """生成参考数据缓存键（M3-8：注入参数参与键计算）"""
        import json as _json
        if gradient_params:
            params_part = _json.dumps(gradient_params, sort_keys=True, ensure_ascii=False, default=str)
        else:
            params_part = 'default'
        # M4-3-OC-1 §3.4：参考数据缓存键同样带窗口指纹（本方法无 risk ⇒ 用 default_risk）
        win_sig = self._candidate_window_signature(None)
        key_string = f"student:{student_id}:reference:gp:{params_part}:win:{win_sig}"
        key_hash = hashlib.md5(key_string.encode('utf-8')).hexdigest()
        cache_key = CacheManager.get_key('ai_analysis', 'plan', f'ref:{key_hash}')
        logger.debug("生成参考数据缓存键", extra={'cache_key': cache_key})
        return cache_key