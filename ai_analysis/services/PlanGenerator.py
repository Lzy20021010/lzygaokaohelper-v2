from common.utils.CacheManager import CacheManager
# 导入期再捕获一次真类引用，**只用于建键**：评测打桩 patch 的是本模块的 `CacheManager` 别名，
# 若建键也走被 patch 的对象，键会变成 MagicMock ⇒ 任何「按键族分计」的取证都无法归类
# （plan_eval.generate_for_case 的方案键族红线会被误报成 5 次）。读写仍走 CacheManager，行为不变。
from common.utils.CacheManager import CacheManager as _CACHE_KEY_REF
from django.conf import settings
from scipy.optimize import linear_sum_assignment
from core_data.models import AdmissionMajorCode, AdmissionData
from core_data.services.ref_data import (
    calc_ref_rank, calc_ref_score, load_year_totals, row_combo)
from django.utils import timezone
from workflow.services.PlanExportService import DISPLAY_NAME_FALLBACK  # DATA-6c：姓名兜底单点，禁在本模块另写字面量
from .GradientCalculator import GradientCalculator
from .ScoreRankConverter import ScoreRankConverter
from .GradientPredictor import GradientPredictor
import numpy as np
import hashlib
import logging

logger = logging.getLogger(__name__)


def _pos_int(value):
    """'119155' -> 119155；''/None/'待定'/'0' -> None（与 rankapi._pos_int 同口径）。

    🔴 与 ref_data._as_int 的区别：本函数把 0 视为「无值」，_as_int 保留 0。
       位次为 0 无意义，故生成侧用本函数；分数/计划数用 _as_int。
    """
    s = str(value).strip() if value is not None else ''
    if not s.isdigit():
        return None
    v = int(s)
    return v if v > 0 else None


class HungarianPlanGenerator:
    """
    基于匈牙利算法的志愿方案生成器
    
    核心功能：
    1. 构建代价矩阵（综合录取概率、地域偏好、专业匹配度）
    2. 使用匈牙利算法求解最优分配
    3. 生成冲稳保梯度方案
    
    志愿数量配置（生效值见 settings.AI_ANALYSIS_CONFIG['plan']['volunteer_slots']）：
    - 福建普通高考专科批：40 个志愿（默认）
    - 福建高职分类考试：30 个志愿（默认）
    """
    # 志愿数量默认值（类属性兜底，实际生效值由 settings 覆盖）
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
        
        # 🔴 志愿上限以 settings 为准（改配置即生效，不需改代码）；类属性仅作兜底
        _slots = ((settings.AI_ANALYSIS_CONFIG or {}).get('plan') or {}).get('volunteer_slots') or {}
        self.volunteer_slots = {**self.VOLUNTEER_SLOTS, **_slots}

        logger.info("HungarianPlanGenerator 初始化完成", extra={
            'volunteer_slots': self.volunteer_slots,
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

        # M4-3-OC-2 §4.6：先解析档位锚点（含 Y_ref），把口径写进缓存键，再查缓存。
        # 🔴 顺序不能反：键里少了 tier 段 ⇒ 换参考年/改 p_lo 仍命中旧方案，且能正常跑完看起来像通过
        #    （OC-3 的 limit、GAP-1 的口径是同族病）。enabled=False 时本调用不查库、tag 落 'tieroff'，
        #    回退路径零额外开销（实测增幅见验收记录 §耗时）。
        tier_anchor = self._resolve_tier_anchor(student)
        # 尝试从缓存获取（注入参数参与键计算，不同参数不串档）
        cache_key = self._generate_cache_key(student.id, risk_preference, gradient_params,
                                             anchor_tag=self._anchor_tag(tier_anchor))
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
            student, candidate_majors, gradient_params, tier_anchor=tier_anchor)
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
            tier_anchor=tier_anchor,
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
            tier_anchor=tier_anchor,
        )
        logger.info("志愿方案生成成功", extra={
            'plan_size': len(result['optimal_plan'])
        })

        # 缓存结果
        timeout = settings.CACHE_TIMEOUT.get('ai_analysis', 720)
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
        # M4-3-OC-2 §4.6：参考数据与方案共用档位锚点口径 ⇒ 同一 tier 段进键，两边标签不会打架
        tier_anchor = self._resolve_tier_anchor(student)
        cache_key = self._generate_reference_cache_key(student.id, gradient_params,
                                                       anchor_tag=self._anchor_tag(tier_anchor))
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
            student, candidate_majors, gradient_params, tier_anchor=tier_anchor)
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

        # 缓存结果（计算中间态：长 TTL 兜底，真正失效靠数据版本号）
        timeout = settings.CACHE_TIMEOUT.get('ai_analysis_intermediate', 7200)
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
                                                 student.candidate_type, year,
                                                 province=student.exam_province)
            if r2 is not None:
                return r2, "converted"
        return None, "none"

    def _eq_for_record(self, R, student, t, gap_mode, student_score):
        """🔴 词 §6：窗口侧「取等位分的那一行」只在这里（与内核 `_eq_for_year` 同一开关同一判定）。

        `raw` ⇒ 原始分；`eq` ⇒ 位次经**该条录取记录自身年份** t 的表换算；任何取不到 ⇒ None，
        由调用方逐条降级裸分差——🔴 不抛错、不丢候选（VE 全走这条，BC-1/CF-1）。
        M4-3-OC-8：`from_year`＝**报考年**（🔴 不是候选录取年）⇒ 相邻年先换算位次再查该年表；
        跨两年以上／VE／无表 ⇒ k=1 旧行为。`eq_memo` 按年份缓存的结构保持不动（词 §2.8）。
        """
        if gap_mode == "raw":
            return student_score
        if R is None or t is None:
            return None
        # M4-3-OC-9d：审定换算系数存在 ⇒ 传 k_override；否则 None ⇒ 完全退回自算 k_plan
        k = ScoreRankConverter.resolve_k(student.exam_type,
                                         student.candidate_type,
                                         self._student_year(student))
        return ScoreRankConverter.rank_to_score(R, student.exam_type,
                                               student.candidate_type, int(t),
                                               from_year=self._student_year(student),  # 🔴 报考年
                                               k_override=k, province=student.exam_province)

    # ---------- M4-3-OC-2：档位锚点（tier）／分位定档／反推 DeltaSafeMin ----------
    # 🔴 词 §2：两个「档」不得混用——gradient＝冲/稳/保（候选相对考生的难度）；
    #    tier＝院校档位＝(education_level, school_nature)。主档 4 组，SF/HM/OB 显式排除在外
    #    （实测：SF 中外合作 10 所／HM 港澳 4 所／OB 境外 2 所，2025 仅 12 行有效录取；
    #     🔴 禁把 SF 并进 PR——会把民办 p40 带偏，而 anchor=326 是全笔最关键的数字之一）。
    TIERS = (('UG', 'PU'), ('UG', 'PR'), ('JC', 'PU'), ('JC', 'PR'))
    TIER_LABELS = {('UG', 'PU'): '本科公办', ('UG', 'PR'): '本科民办',
                   ('JC', 'PU'): '专科公办', ('JC', 'PR'): '专科民办'}
    # 🔴 M4-3-OC-4：VE 锚点池＝**单池**（exam_type='VE' + candidate_type + y_ref），
    #    不引入 education_level / school_nature 维度。'*' 是占位符，只为复用同一套缓存键格式。
    VE_POOL_TIER = ('*', '*')

    @staticmethod
    def _tier_cfg():
        """tier_anchor 配置单点读取（词 §8 开关）。缺块 ⇒ 视为关闭，行为与本笔前一致。"""
        ta = (settings.AI_ANALYSIS_CONFIG or {}).get('tier_anchor') or {}
        return {
            'enabled': bool(ta.get('enabled', False)),
            'p_lo': float(ta.get('p_lo', 0.85)),
            'd_safe': float(ta.get('d_safe', 50.0)),
            'safe_over': float(ta.get('safe_over', 50.0)),
            'pool_min_n': int(ta.get('pool_min_n', 30)),
            'slot_ratios': ta.get('slot_ratios') or {},
        }

    def _tier_cfg_skeleton(self):
        """未解析锚点时的占位留痕（开关关闭/旧调用路径）——🔴 键位必须在，否则验收无法归因。"""
        cfg = self._tier_cfg()
        return {'enabled': cfg['enabled'], 'y_ref': None, 'student_eq': None,
                'p_lo': cfg['p_lo'], 'd_safe': cfg['d_safe'], 'safe_over': cfg['safe_over'],
                'rank': None, 'rank_source': None, 'tiers': {}, 'target_tier': None,
                'delta_safe_min': None,
                'degraded': None if cfg['enabled'] else 'disabled', 'anchor_weak': False,
                'regraded': {'safe_to_stable': 0, 'stable_to_safe': 0,
                             'other_changes': 0, 'safe_deep_flagged': 0},
                'regrade_detail': []}

    @staticmethod
    def _anchor_tag(anchor):
        """缓存指纹的 tier 段（词 §4.6）：`tierp{p_lo}:d{d_safe}@Y{y_ref}`；关闭 ⇒ `tieroff`。

        🔴 口径变了而键不变 ⇒ 7200s 内命中旧方案、且能正常跑完看起来像通过（OC-3/GAP-1 同款病）。
        Y_ref 进键的理由：换参考年＝换整张锚点表，必须失效；代价是每次生成前多两次小查询（已实测）。
        """
        cfg = HungarianPlanGenerator._tier_cfg()
        if not cfg['enabled']:
            return 'tieroff'
        # 🔴 修正（判据 12 抓到）：`anchor` 为空只表示「调用方没传锚点对象」（单测/探针直接算键），
        #    此时**不能**误落成 'tieroff'——否则 p_lo/d_safe 的变更永远进不了键，
        #    「改了配置线上没变」这个 OC-3/GAP-1 同款假通过又回来了。Y_ref 段仅在已知时追加。
        y = (anchor or {}).get('y_ref')
        return 'tierp%s:d%s%s' % (('%g' % cfg['p_lo']), ('%g' % cfg['d_safe']),
                                  ('@Y%s' % y) if y else '')

    def _anchor_year(self, exam_type, ct, student_year):
        """Y_ref = max(y < 考生报考年 且该 (exam_type, candidate_type) 下存在有效 lowest_score)。

        🔴 M4-3-OC-5（Lzy 2026-10-24 裁决）：**只能用报考年之前的数据**——出方案时当年录取尚未发生，
           取当年＝用未来数据（look-ahead）。旧实现（`<= 报考年`）已废止，勿回退。
        🔴 不硬编码 `报考年 - 1`：报考年-1 若恰好无有效分，退到更早的最近有数据年；
           🔴 **绝不回落到报考年当年**（这是本笔的全部意义）。
        🔴 有效＝Python 侧 `_parse_score` 可解析且 > 0（该列 CharField，含 NULL/空串，禁 SQL CAST）。
        """
        if student_year is None:
            return None
        years = (AdmissionData.objects
                 .filter(admission_major__admission_code__exam_type=exam_type,
                         admission_major__candidate_type=ct,
                         admission_major__admission_code__admission_year__lt=student_year)
                 .exclude(lowest_score__isnull=True).exclude(lowest_score='')
                 .values_list('admission_major__admission_code__admission_year', flat=True)
                 .distinct().order_by('-admission_major__admission_code__admission_year'))
        for y in years:
            iy = GradientCalculator._to_int(y)
            if iy is None:
                continue
            vals = (AdmissionData.objects
                    .filter(admission_major__admission_code__exam_type=exam_type,
                            admission_major__candidate_type=ct,
                            admission_major__admission_code__admission_year=iy)
                    .values_list('lowest_score', flat=True))
            if any((v is not None and v > 0)
                   for v in (GradientCalculator._parse_score(x) for x in vals)):
                if student_year - iy >= 2:
                    # M4-3-OC-5：报考年-1 无有效分 ⇒ 退到更早年份。不阻断，但必须留痕，
                    # 否则「锚点其实是 3 年前的口径」会静默通过验收。
                    logger.warning("Y_ref 早于报考年-1，锚点口径偏离一年以上", extra={
                        'exam_type': exam_type, 'candidate_type': ct,
                        'student_year': student_year, 'y_ref': iy,
                        'gap_years': student_year - iy})
                return iy
        return None

    def _tier_pool(self, exam_type, ct, y_ref, tier):
        """某档位全量池的录取最低分分布 → {'n','scores','p40','p50','p_max','from_cache'}。

        🔴 词 §3.1 硬约束：**必须查全量档案，禁用候选窗口内的数据算分位**——窗口是 |Δ| 升序截断的，
        窗内算出的 p40 会聚在考生分数附近（恒等于考生分减几十），毫无意义。OC-3 后 GK 窗口＝全池
        只是巧合，不得作为实现依据（limit 一调小就静默错）。判据 2 即测这一点。
        缓存键含 exam_type/candidate_type/y_ref/tier 四元，缺一即串档（词 §4.1）。
        """
        el, nature = tier
        ident = '%s:%s:%s:%s/%s' % (exam_type, ct, y_ref, el, nature)
        # 数据版本号进键：导入后旧锚点自动 miss，TTL 仅作内存兜底。
        rev = CacheManager.get_data_revision()
        key = _CACHE_KEY_REF.get_key('ai_analysis', 'tier_anchor', f'r{rev}:{ident}')   # 建键用真类，见文件头注释
        hit = CacheManager.get(key)
        if isinstance(hit, dict) and hit.get('scores') is not None:
            out = dict(hit)
            out['from_cache'] = True
            logger.debug("档位锚点池缓存命中", extra={'tier': ident, 'n': out.get('n')})
            return out
        qs = AdmissionData.objects.filter(
            admission_major__admission_code__exam_type=exam_type,
            admission_major__candidate_type=ct,
            admission_major__admission_code__admission_year=y_ref,
        )
        if exam_type != 'VE':                 # 🔴 VE 单池：不加层次/性质过滤
            qs = qs.filter(
                admission_major__admission_code__university__education_level=el,
                admission_major__admission_code__university__school_nature=nature,
            )
        rows = qs.values_list('lowest_score', flat=True)
        scores = sorted(v for v in (GradientCalculator._parse_score(x) for x in rows)
                        if v is not None and v > 0)
        n = len(scores)
        # 词 §3.1 字面式：p40 = sorted[min(n-1, int(n*0.40))]（分位取「样本点」，不做插值——不编造）
        stats = {'n': n, 'scores': scores,
                 'p40': (scores[min(n - 1, int(n * 0.40))] if n else None),
                 'p50': (scores[min(n - 1, int(n * 0.50))] if n else None),
                 'p_max': (scores[-1] if n else None), 'from_cache': False}
        CacheManager.set(key, {k: stats[k] for k in ('n', 'scores', 'p40', 'p50', 'p_max')},
                         timeout=settings.CACHE_TIMEOUT.get('ai_analysis_intermediate', 7200))
        logger.info("档位锚点池缓存未命中，已重算", extra={
            'tier': ident, 'n': n, 'p40': stats['p40'], 'p50': stats['p50'], 'p_max': stats['p_max']})
        return stats

    def _resolve_tier_anchor(self, student, eq_score=None, y_ref_override=None):
        """词 §3.1→§3.5：锚点表 → 考生分位 → target_tier → 反推 DeltaSafeMin（逐考生，禁全局常量）。

        返回结构即 §4.6 `tier_anchor_debug`（缺字段＝验收无法归因＝未完成）。
        """
        cfg = self._tier_cfg()
        out = {'enabled': cfg['enabled'], 'y_ref': None, 'student_eq': None,
               'p_lo': cfg['p_lo'], 'd_safe': cfg['d_safe'], 'safe_over': cfg['safe_over'],
               'rank': None, 'rank_source': None, 'tiers': {}, 'target_tier': None,
               'delta_safe_min': None, 'degraded': None, 'anchor_weak': False,
               'regraded': {'safe_to_stable': 0, 'stable_to_safe': 0,
                            'safe_to_pillow': 0, 'other_changes': 0, 'safe_deep_flagged': 0},
               'regrade_detail': []}
        if not cfg['enabled']:
            return out
        et, ct = student.exam_type, student.candidate_type
        year = self._student_year(student)
        y_ref = y_ref_override or self._anchor_year(et, ct, year)
        out['y_ref'] = y_ref
        if y_ref is None:
            out['degraded'] = 'no_anchor_data'      # 锚点表全空（词 §3.5「或锚点表全空」分支）
            logger.warning("档位锚点表为空，本笔整体降级", extra={
                'student_id': student.id, 'exam_type': et, 'candidate_type': ct,
                'student_year': year})
            return out
        R, rank_source = self._resolve_student_rank(student)
        out['rank'], out['rank_source'] = R, rank_source
        # 🔴 M4-3-OC-4：VE-GS 的 E 只能取录入值——VE 无位次→等位分的通路，
        #    `_eq_for_record` 对 VE 恒 None（会直接降级 no_eq）。E 与 anchor 同为 Y_ref 尺度 ⇒ 可相减。
        if et == 'VE' and (ct or '') == 'GS':
            m_eq = GradientCalculator._parse_score(getattr(student, 'manual_eq_score', None))
            if m_eq is not None:
                eq_score = m_eq
                out['rank'] = None
                out['rank_source'] = 'manual_eq_score'
        if eq_score is None:
            # 🔴 等位分取 GAP-1 口径（E = rank_to_score(R, et, ct, Y_ref)）；GAP-1 的 raw 开关在这里
            #    同样生效（_eq_for_record 是 GAP-1 §6 的单点），不另起炉灶。
            eq_score = self._eq_for_record(R, student, y_ref, GradientCalculator.gap_mode_flag(),
                                           GradientCalculator._parse_score(getattr(student, 'score', None)))
        out['student_eq'] = float(eq_score) if eq_score is not None else None
        if eq_score is None:
            out['degraded'] = 'no_eq'               # ⇒ delta_safe_min 保持 None，档位回退 safe.min（词 §3.5）
            return out

        tiers_iter = (self.VE_POOL_TIER,) if et == 'VE' else self.TIERS
        for tier in tiers_iter:
            st = self._tier_pool(et, ct, y_ref, tier)
            pct = (sum(1 for x in st['scores'] if x <= eq_score) / st['n']) if st['n'] else None
            reason = None
            if st['n'] == 0:
                reason = 'empty_pool'
            elif pct >= 1.0:
                reason = 'pctile_1.0'                # 考生高于该池全部 ⇒ 整池浪费志愿位，排除
            elif pct < cfg['p_lo']:
                reason = 'pctile_below_lo'
            out['tiers']['%s/%s' % tier] = {
                'label': self.TIER_LABELS.get(tier) or '高职分类（单池）', 'n': st['n'], 'p40': st['p40'],
                'p50': st['p50'], 'p_max': st['p_max'],
                'pctile': round(pct, 4) if pct is not None else None,
                'eligible': bool(st['n'] and cfg['p_lo'] <= pct < 1.0),
                'reason': reason, 'from_cache': st['from_cache'],
            }
        tiers = out['tiers']
        A = {t: v for t, v in tiers.items() if v['eligible']}
        withdata = {t: v for t, v in tiers.items() if v['pctile'] is not None}
        if A:
            target = min(A, key=lambda t: (A[t]['p40'], t))          # 够得上的最深档＝anchor 最小
        elif withdata and all(v['pctile'] >= 1.0 for v in withdata.values()):
            target = max(withdata, key=lambda t: (withdata[t]['p40'], t))
            out['degraded'] = 'above_pool'                           # 词 §3.6.1 已知边界（本科池上限）
            out['anchor_weak'] = True
        elif withdata:
            target = max(withdata, key=lambda t: (withdata[t]['pctile'], t))
            out['degraded'] = 'below_p_lo'                           # 词 §3.3 ③ 第一种兜底（§5 判据 3 命名）
        else:
            out['degraded'] = 'no_anchor_data'
            return out
        out['target_tier'] = target
        anchor_p40 = tiers[target]['p40']
        out['delta_safe_min'] = round(float(eq_score) - float(anchor_p40), 1)
        if tiers[target]['n'] < cfg['pool_min_n']:
            out['anchor_weak'] = True
        logger.info("分位定档完成", extra={
            'student_id': student.id, 'exam_type': et, 'candidate_type': ct,
            'y_ref': y_ref, 'student_eq': out['student_eq'], 'p_lo': cfg['p_lo'],
            'target_tier': target, 'anchor_p40': anchor_p40,
            'delta_safe_min': out['delta_safe_min'], 'degraded': out['degraded'],
            'anchor_weak': out['anchor_weak'],
            'cache_miss': sum(1 for v in tiers.values() if not v['from_cache']),
            'pctiles': {t: tiers[t]['pctile'] for t in tiers}})
        return out

    def _slot_ratio_counts(self, exam_type, risk_preference):
        """词 §4.4：按 exam_type 区分的席位数；🔴 enabled=False 时返回 None ⇒ 走旧 30/50/20 比例路径。

        🔴 M4-3-OC-6：aggressive/conservative 已下线 ⇒ 非 balanced 一律按 balanced 取数。
           **不得让它返回 None**：返回 None 会退到三段旧路径，垫层静默消失而方案照样出得来
           ⇒ 那是「能跑完但不分层」的假通过，验收查不出来。
        """
        cfg = self._tier_cfg()
        if not cfg['enabled']:
            return None
        ratios = (cfg['slot_ratios'] or {}).get(exam_type) or {}
        return ratios.get(risk_preference) or ratios.get('balanced')

    def _regrade_gradients(self, gaps, gradients, anchor, cfg, rush_max=-5.0):
        """词 §4.2：用逐考生 DeltaSafeMin **就地重判** gradient（不改内核、不改 gaps 数值）。

        🔴 逐 major 记录「内核原判」与「重判后」，两个方向分开计数（§4.6 `regraded`）——
        否则验收分不清「评分形状变了」与「档位标签变了」。
        🔴 rush 边界（rush.max，现值 -5）保留不动，本笔只重划 stable/safe 的分界。
        """
        dsm = (anchor or {}).get('delta_safe_min')
        if dsm is None:            # 降级（no_eq / no_anchor_data）⇒ 完全不重判，退回 safe.min
            return gradients
        counters = anchor.setdefault('regraded', {})
        detail = anchor.setdefault('regrade_detail', [])
        safe_over = cfg['safe_over']
        d_safe = cfg['d_safe']            # 🔴 M4-3-OC-6：垫层分界＝DeltaSafeMin + d_safe
        for mid, gap in gaps.items():
            if gap is None:
                continue
            old = gradients.get(mid)
            if gap >= dsm + d_safe:
                want = 'pillow'          # 垫：兜底段（最后的安全阀）
            elif gap >= dsm:
                want = 'safe'
            elif gap >= rush_max:
                want = 'stable'
            else:
                want = 'rush'
            if want != old:
                gradients[mid] = want
                if old == 'safe' and want == 'stable':
                    counters['safe_to_stable'] = counters.get('safe_to_stable', 0) + 1
                elif old == 'stable' and want == 'safe':
                    counters['stable_to_safe'] = counters.get('stable_to_safe', 0) + 1
                elif old == 'safe' and want == 'pillow':
                    counters['safe_to_pillow'] = counters.get('safe_to_pillow', 0) + 1
                else:
                    counters['other_changes'] = counters.get('other_changes', 0) + 1
                if len(detail) < 20:
                    detail.append({'major_id': mid, 'from': old, 'to': want, 'gap': gap})
            # 词 §4.7：保底过深的相对告警（Δ > DSM + safe_over），🔴 仅标注、不改归档
            if want == 'safe' and gap > dsm + safe_over:
                counters['safe_deep_flagged'] = counters.get('safe_deep_flagged', 0) + 1
        logger.info("档位按 DeltaSafeMin 重判", extra={
            'delta_safe_min': dsm, 'rush_max': rush_max,
            'safe_to_stable': counters.get('safe_to_stable', 0),
            'stable_to_safe': counters.get('stable_to_safe', 0),
            'other_changes': counters.get('other_changes', 0),
            'safe_deep_flagged': counters.get('safe_deep_flagged', 0),
            'candidates': len(gaps)})
        return gradients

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

        # ② 需求硬过滤（BE-W17-1，v3）：专业 → 地域 → 学费 → 办学性质 → 招生类别，
        #    强弱顺序施加；候选不足 MIN_CANDIDATES 时按逆序逐级放宽（详见 _apply_demand_filters）。
        #    🔴 school_category / special_req / other 为「仅参考」，禁进过滤链。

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

        # BE-W17-1：需求硬过滤（在分数带预筛之前缩池，放宽层级随日志留痕）
        pool_ids, relax_level = self._apply_demand_filters(student, pool_ids, preferences)
        logger.info("需求硬过滤完成", extra={
            'student_id': student.id,
            'pool_after_filter': len(pool_ids),
            'relax_level': relax_level,
        })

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

    # ---------- BE-W17-1：v3 需求硬过滤 ----------

    DEMAND_MIN_CANDIDATES = 30

    @staticmethod
    def _demand_conditions(preferences):
        """把 v3 preferences 拆成 5 级硬条件（强 → 弱）。

        每级为 (名称, 判定函数(row)->bool)；row 为 dict，键见 _demand_rows。
        偏好为空 ⇒ 对应级不产出（不施加）。
        """
        prefs = preferences or {}
        dim = prefs.get('dim_pref') or {}
        conds = []

        # 1 专业偏好：CA 大类 / SC 小类 / EX 专业名，任一粒度命中即可
        majors = prefs.get('major_preference') or []
        cats = [m.get('cat') for m in majors if m.get('lvl') == 'CA' and m.get('name')]
        subs = [m.get('sub') or m.get('name') for m in majors if m.get('lvl') == 'SC' and (m.get('sub') or m.get('name'))]
        names = [m.get('name') for m in majors if m.get('lvl') == 'EX' and m.get('name')]
        if cats or subs or names:
            def _major_ok(row, cats=cats, subs=subs, names=names):
                if cats and row['major_category'] in cats:
                    return True
                if subs and row['sub_category'] in subs:
                    return True
                if names and row['major_name'] in names:
                    return True
                return False
            conds.append(('major', _major_ok))

        # 2 地域偏好：命中省 或 命中城市
        regions = prefs.get('region_preference') or []
        prvs = {r.get('prv') for r in regions if r.get('prv')}
        ctys = {r.get('cty') for r in regions if r.get('cty')}
        if prvs or ctys:
            def _region_ok(row, prvs=prvs, ctys=ctys):
                return row['region'] in prvs or row['city'] in ctys
            conds.append(('region', _region_ok))

        # 3 学费上限：未知（None/待定/免费）不算超标，保留
        tuition_max = dim.get('tuition_max')
        if isinstance(tuition_max, (int, float)) and tuition_max > 0:
            def _tuition_ok(row, cap=float(tuition_max)):
                fee = row['tuition_fee']
                if fee is None:
                    return True
                return fee <= cap
            conds.append(('tuition', _tuition_ok))

        # 4 办学性质
        natures = [n for n in (dim.get('school_nature') or []) if n]
        if natures:
            conds.append(('nature', lambda row, ns=set(natures): row['school_nature'] in ns))

        # 5 招生类别：与候选池同口径，用 project_name 关键词派生 6 类
        cands = [c for c in (dim.get('candidate_categories') or []) if c]
        if cands:
            from core_data.views.rankapi import CANDIDATE_CATEGORY_KEYWORDS
            kws = []
            for c in cands:
                kws.extend(CANDIDATE_CATEGORY_KEYWORDS.get(c) or [])
            kws = [k for k in kws if k]
            if kws:
                conds.append(('candidate_category',
                              lambda row, ks=tuple(kws): any(k in (row['project_name'] or '') for k in ks)))

        return conds

    @staticmethod
    def _demand_rows(pool_ids):
        """一次取齐硬过滤所需字段，返回 {id: row}。🔴 只读、不写库。"""
        rows = {}
        for (mid, cat, sub, name, region, city, nature, pname) in (
            AdmissionMajorCode.objects
            .filter(id__in=pool_ids)
            .values_list('id',
                         'major__major_category', 'major__sub_category', 'major__major_name',
                         'admission_code__university__region',
                         'admission_code__university__city',
                         'admission_code__university__school_nature',
                         'admission_code__project_name')
        ):
            rows[mid] = {
                'major_category': cat, 'sub_category': sub, 'major_name': name,
                'region': region, 'city': city, 'school_nature': nature,
                'project_name': pname, 'tuition_fee': None,
            }
        return rows

    def _apply_demand_filters(self, student, pool_ids, preferences):
        """按 v3 需求逐级硬过滤；不足 DEMAND_MIN_CANDIDATES 时按逆序放宽。

        Returns: (ids, relax_level) — relax_level = 被放宽掉的级数（0 表示全部生效）。
        🔴 偏好为空 ⇒ 原样返回，relax_level=0（与基线逐位等价）。
        """
        conds = self._demand_conditions(preferences)
        if not conds or not pool_ids:
            return list(pool_ids), 0

        rows = self._demand_rows(pool_ids)
        # 学费只有走 AdmissionData 才能取到，单独补齐（CharField，走既有解析口径）
        fee_map = {}
        for mid, raw in (AdmissionData.objects
                         .filter(admission_major_id__in=pool_ids)
                         .values_list('admission_major_id', 'tuition_fee')):
            if mid not in fee_map:
                fee_map[mid] = self._parse_tuition_fee(raw)
        for mid, row in rows.items():
            row['tuition_fee'] = fee_map.get(mid)

        def _keep(all_applied):
            """按给定条件集过滤；条件集为空 ⇒ 全量（放宽到底）。"""
            if not all_applied:
                return list(pool_ids)
            return [mid for mid in pool_ids
                    if all(fn(rows[mid]) for _n, fn in all_applied)]

        applied = list(conds)          # 强 → 弱；放宽从尾部开始
        keep = _keep(applied)
        relax_level = 0
        while len(keep) < self.DEMAND_MIN_CANDIDATES and applied:
            applied.pop()              # 去掉最弱一级
            relax_level += 1
            keep = _keep(applied)

        if not keep:
            logger.info("需求硬过滤后为空，回落全量候选", extra={'student_id': student.id})
            return list(pool_ids), len(conds)
        return keep, relax_level

    # ---------- BE-W17-1：v3 软打分 ----------

    @staticmethod
    def _calc_major_match(major, preferences):
        """专业匹配度（0.2 权重）：命中 1.0；同大类 0.6；未命中或偏好为空 0.5。"""
        majors = (preferences or {}).get('major_preference') or []
        if not majors:
            return 0.5
        cat = getattr(getattr(major, 'major', None), 'major_category', None)
        sub = getattr(getattr(major, 'major', None), 'sub_category', None)
        name = getattr(getattr(major, 'major', None), 'major_name', None)
        for m in majors:
            lvl = m.get('lvl')
            if lvl == 'CA' and m.get('name') and m.get('name') == cat:
                return 1.0
            if lvl == 'SC' and sub and (m.get('sub') or m.get('name')) == sub:
                return 1.0
            if lvl == 'EX' and name and m.get('name') == name:
                return 1.0
        for m in majors:
            if cat and m.get('cat') and m.get('cat') == cat:
                return 0.6
        return 0.5

    @staticmethod
    def _calc_region_match(major, preferences):
        """地域匹配度（0.2 权重）。

        命中精确目标 1.0（条目指定城市 ⇒ 比城市；条目只到省 ⇒ 比省份）；
        同省但不同市 0.6；未命中或偏好为空 0.5。
        """
        regions = (preferences or {}).get('region_preference') or []
        if not regions:
            return 0.5
        uni = getattr(getattr(major, 'admission_code', None), 'university', None)
        region = getattr(uni, 'region', None)
        city = getattr(uni, 'city', None)
        for r in regions:
            if r.get('cty'):
                if city and r['cty'] == city:
                    return 1.0
            elif r.get('prv'):
                if region and r['prv'] == region:
                    return 1.0
        for r in regions:
            if r.get('prv') and region and r['prv'] == region:
                return 0.6
        return 0.5

    def _predict_all_gradients(self, student, candidate_majors, gradient_params=None,
                               tier_anchor=None):
        """
        批量计算所有候选专业的档位与分差（M3-8）

        M4-3-OC-2 §4.2：拿到内核原判后，用**逐考生** `DeltaSafeMin` 就地重判 gradient
        （不改内核、不改 gaps 数值）。tier_anchor 为 None 时本方法自行解析（未启用则空转），
        ⇒ 方案路径与参考数据路径的档位标签始终一致。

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

        # M4-3-OC-2 §4.2：重判需要内核回传的 rush.max（保留不动，只重划 stable/safe 分界）
        if tier_anchor is None:
            tier_anchor = self._resolve_tier_anchor(student)
        rush_max = (((effective_params or {}).get('gap_ranges_used') or {}).get('rush') or {}).get('max')
        if rush_max is None:
            rush_max = -5.0                                    # settings 缺省（词 §3.4：rush.max 现值保留）
        self._regrade_gradients(gaps, gradients, tier_anchor, self._tier_cfg(),
                                rush_max=float(rush_max))
        logger.info("批量档位计算完成", extra={
            'success_count': success_count,
            'fail_count': fail_count,
            'total_count': len(candidate_majors),
            'delta_safe_min': (tier_anchor or {}).get('delta_safe_min'),
            'regraded': (tier_anchor or {}).get('regraded')})
        return gradients, gaps, effective_params

    def _build_cost_matrix(self, student, candidate_majors, gradients, gaps,
                           preferences, risk_preference, effective_gap_ranges=None,
                           tier_anchor=None):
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
        num_slots = self.volunteer_slots.get(student.exam_type, 30)

        # 成本矩阵维度：volunteers × candidates
        cost_matrix = np.zeros((num_slots, num_candidates))

        # 获取风险权重（🔴 enabled=False 时 counts=None ⇒ 完全走原 30/50/20 比例路径）
        weights = self.risk_weights.get(risk_preference, self.risk_weights['balanced'])
        counts = self._slot_ratio_counts(student.exam_type, risk_preference)   # 词 §4.4
        dsm = (tier_anchor or {}).get('delta_safe_min')
        d_safe = (tier_anchor or {}).get('d_safe') or self._tier_cfg()['d_safe']
        if counts:
            logger.info("配比按 exam_type 生效（软约束）", extra={
                'exam_type': student.exam_type, 'risk': risk_preference,
                'counts': counts, 'num_slots': num_slots})

        # [2] Lzy 2026-11-15 裁定：席位制为**硬约束**。跨档配对代价置 OVER_CAP，
        #     求解后过滤 ⇒ 该档候选不足时席位空出，绝不拿别档候选凑数。
        slot_bands = ([self._assign_gradient(i, num_slots, weights, counts=counts)
                       for i in range(num_slots)] if counts else None)
        cand_bands = [gradients.get(m.id) if counts else None for m in candidate_majors]
        OVER_CAP = 1e6

        for i in range(num_slots):
            for j, major in enumerate(candidate_majors):
                # 该志愿位置的梯度类型（目标档位）
                target_band = (slot_bands[i] if slot_bands is not None
                               else self._assign_gradient(i, num_slots, weights, counts=counts))

                # 梯度适配度（分差口径，M3-8/Q9；🔴 safe 位方向性由 M4-3-OC-2 §4.3 引入）
                gradient_fit = self._calculate_gradient_fit(
                    gaps.get(major.id), gradients.get(major.id), target_band, effective_gap_ranges,
                    delta_safe_min=dsm, d_safe=d_safe
                )

                # 🔴 BE-W17-1：恢复地域/专业匹配打分（v3 口径：region_preference / major_preference）。
                # 权重恒为 0.6/0.2/0.2，禁改；偏好为空时两项均返 0.5 ⇒ 与 BE-W16-1 的 0.6g+0.2 完全等价。
                region_fit = self._calc_region_match(major, preferences)
                major_fit = self._calc_major_match(major, preferences)
                total_score = gradient_fit * 0.6 + region_fit * 0.2 + major_fit * 0.2

                # 代价 = 1 - 得分
                cost_matrix[i, j] = 1.0 - total_score
                cb = cand_bands[j]
                if counts and cb is not None and cb != target_band:
                    cost_matrix[i, j] = OVER_CAP

        logger.info("代价矩阵构建完成", extra={'matrix_shape': cost_matrix.shape})
        return cost_matrix

    # 为每个志愿位置分配梯度类型
    def _assign_gradient(self, slot_index, total_slots, weights, counts=None):
        """目标档位分配。counts＝本笔席位制（词 §4.4，按 exam_type 的 10/20/10 等）；
        counts 为 None（开关关闭/无该档配置）⇒ 原 `position_ratio` 硬切三段行为逐字不变。
        🔴 席位是**软约束**：候选不足时该组可以不满，绝不拿别组候选凑数（判据 9 允许 ≤2 席偏离）。
        """
        if counts:
            seq = (['rush'] * int(counts.get('rush', 0))
                   + ['stable'] * int(counts.get('stable', 0))
                   + ['safe'] * int(counts.get('safe', 0))
                   + ['pillow'] * int(counts.get('pillow', 0)))
            if seq:
                # 席位总数与配置不符 ⇒ 按配置顺序取前 total_slots／不足则末位顺延（确定性，不抛错）
                return seq[slot_index] if slot_index < len(seq) else seq[-1]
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
    def _calculate_gradient_fit(self, gap, gradient, target_band, gap_ranges=None,
                                 delta_safe_min=None, d_safe=50.0):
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
            return 0.5  # 未定档（如 VE 人工）：中性——🔴 本笔不动这一行（判据 6b 的前提）
        # 🔴 M4-3-OC-2 §4.3：**只改 safe 分支**。OC-3 实证「够保就满分」的亏只发生在 safe 位
        #   （Δ=+6 与 Δ=+178 同为 1.0 ⇒ 窗内 353–1308 条深保候选一条选不上，VERIFY-52）。
        #   改为贴着 DeltaSafeMin 最优：fit = max(0, 1 - |Δ - DSM| / d_safe)。
        # 🔴 rush/stable 位保持现状不动：二者没有业务口径支撑，自创形状＝凭空造参数；
        #   stable 内部平坦（Δ=0 与 Δ=60 同为 1.0）属已知遗留，登记 M4-3-OC-2-R8，不在本笔解。
        if target_band == 'safe' and delta_safe_min is not None and gap is not None:
            # 🔴 M4-3-O7（Lzy 2026-10-25 定案）：safe 位恢复「同档优先」。
            #   本分支由 M4-3-OC-2 §4.3 引入时排在 `gradient == target_band` 兜底之前
            #   ⇒ safe 位独独失去「同档候选拿 1.0」的加成（rush/stable 位仍有）。
            #   实测：重判后 safe 候选仅占池子 7%–10%，stable 候选 2200–2400 条溢出，
            #   在 safe 位上靠 region/major（0.4 权重）决胜 ⇒ safe 席位被挤到 7/6/5。
            #   现压低**异档**候选上限（同档一字不动）：
            #   0.6·fit 要压过 0.2 权重项需 fit 差 > 0.333 ⇒ cap 必须 < 0.667。
            #   取 0.5 ＝ `gradient is None` 的既有中性值（非新造常数）；
            #   实测 cap=0.5 与 0.6 结果完全一致 ⇒ 非临界值。
            dist = abs(gap - delta_safe_min)
            fit = round(max(0.0, 1.0 - dist / d_safe), 4)
            if gradient != 'safe':
                fit = min(fit, 0.5)
            logger.debug("保底位适配度（同档不封顶／异档封顶 0.5）", extra={
                'gap': gap, 'gradient': gradient, 'target_band': target_band,
                'delta_safe_min': delta_safe_min, 'distance': dist, 'fit_score': fit})
            return fit
        # 🔴 M4-3-O6（Lzy 2026-10-24 23:15 定案，O6-a）：垫位 fit 由**对称尖峰**改**单侧**。
        #   语义：垫得够深不罚分，垫得不够才罚分——「垫」的职能是防滑档，不是精确命中深度。
        #   🔴 改前的 `abs(gap - target_delta)` ⇒ Δ ≥ Dmin+d_safe+50 即 fit=0：
        #      OC-6 实测 C05 有 108 条 pillow 候选，仅 6 条贴近锚点 ⇒ 席位只填满 6/10。
        #   🔴 本式在 `gap == target_delta` 处连续（缺口 0 ⇒ fit 1.0），无跳变。
        #   🔴 dsm 为 None（no_eq / 无锚点降级）时必须返回中性 0.5：
        #      否则会掉进下面的 stable 兜底分支，因 gap_ranges 无 'pillow' 键而算出 dist=0 ⇒ fit=1.0
        #      ⇒ 全部垫位同分 ⇒ 匈牙利算法任取 ⇒ 垫层退化为随机，且四种判据都查不出来。
        if target_band == 'pillow' and gap is not None:
            if delta_safe_min is None:
                return 0.5
            target_delta = delta_safe_min + d_safe
            # 🔴 单侧：过界不罚（缺口取 0），只罚「垫得不够」的缺口。不得写回 abs() 的任何变体。
            shortfall = max(0.0, target_delta - gap)
            fit = round(max(0.0, 1.0 - shortfall / d_safe), 4)
            logger.debug("垫位适配度（单侧：垫够深不罚 / 垫不够才罚）", extra={
                'gap': gap, 'target_band': target_band, 'delta_safe_min': delta_safe_min,
                'target_delta': target_delta, 'shortfall': shortfall, 'fit_score': fit})
            return fit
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

    def _solve_hungarian(self, cost_matrix):
        """
        使用匈牙利算法求解最优分配
        
        Returns:
            tuple: (row_indices, col_indices) 最优分配的行列索引
        """
        logger.info("开始求解匈牙利算法", extra={'cost_matrix_shape': cost_matrix.shape})

        row_ind, col_ind = linear_sum_assignment(cost_matrix)

        keep = cost_matrix[row_ind, col_ind] < 1e6
        dropped = int((~keep).sum())
        row_ind, col_ind = row_ind[keep], col_ind[keep]
        if dropped:
            logger.info("档位严格配额：空出席位", extra={
                'dropped_slots': dropped, 'kept_slots': int(keep.sum())})

        logger.info("匈牙利算法求解完成", extra={
            'assignment_size': len(row_ind),
            'total_cost': cost_matrix[row_ind, col_ind].sum()
        })
        return row_ind, col_ind

    def _load_year_map(self, candidate_majors, exam_year):
        """B 方案 BE-2：一次性预取「{Y} 当年」「{Y−1} 前一年」「{Y−2}」同 combo 的 AdmissionData。

        🔴 必须显式按年份取：AdmissionData **没有年份字段**，年份只能经
           admission_code.admission_year 过滤。旧实现
           `AdmissionData.objects.filter(admission_major=major).first()` 取到的是
           {Y} 年行，而 prev_* 要的是 {Y−1} ⇒ 旧代码从未取过前一年，属缺陷。

        返回 {(combo, year): AdmissionData}；同 combo 同年多行取
        admission_major_id 更大者（与 rankapi.py 的同年去重口径一致）。
        查不到不返回键 ⇒ 调用方落 None，**不编造**。
        """
        if exam_year is None:
            return {}
        years = {int(exam_year), int(exam_year) - 1}
        # 三年走势：每行还要 {Y−2}，故把候选自身年份一并注入（考生年与数据年可能差一年）
        for _m in candidate_majors:
            _ac = getattr(_m, 'admission_code', None)
            _y = _pos_int(getattr(_ac, 'admission_year', None)) if _ac is not None else None
            if _y:
                years.update({_y, _y - 1, _y - 2})
        uni_ids, major_ids = set(), set()
        for m in candidate_majors:
            ac = getattr(m, 'admission_code', None)
            if ac is None or ac.university_id is None:
                continue
            uni_ids.add(ac.university_id)
            if m.major_id:
                major_ids.add(m.major_id)
        if not uni_ids or not major_ids:
            return {}
        qs = (AdmissionData.objects
              .select_related('admission_major__admission_code')
              .filter(admission_major__admission_code__university_id__in=uni_ids,
                      admission_major__major_id__in=major_ids,
                      admission_major__admission_code__admission_year__in=years)
              .order_by('id'))
        out = {}
        for d in qs.iterator(chunk_size=500):
            am = d.admission_major
            k = (row_combo(am), int(am.admission_code.admission_year))
            cur = out.get(k)
            if cur is None or am.id > cur.admission_major_id:
                out[k] = d
        return out

    # 生成最终方案结果
    def _generate_result(self, student, candidate_majors, gradients, gaps,
                         assignment, risk_preference, effective_params=None,
                         tier_anchor=None):
        """
        生成最终志愿方案结果（M3-8：梯度/分差来自等效分分差内核）
        """
        logger.info("开始生成最终方案结果", extra={
            'student_id': student.id,
            'assignment_size': len(assignment[0]),
            'risk_preference': risk_preference
        })

        row_ind, col_ind = assignment
        exam_year = _pos_int(getattr(student, 'admission_year', None))
        year_map = self._load_year_map(candidate_majors, exam_year)
        # 位次百分位分母：该年该考生类别一分一段表尾累计人数（VE 无表 ⇒ 空 ⇒ 落 None）
        year_totals = load_year_totals(
            getattr(student, 'exam_type', None),
            {getattr(_m, 'candidate_type', None) for _m in candidate_majors},
            {_y for (_c, _y) in year_map},
            getattr(student, 'exam_province', None))
        ref_basis = {
            'schema_version': 2,
            'student_rank': _pos_int(student.rank),
            'exam_type': str(student.exam_type),
            'candidate_type': str(student.candidate_type),
            'data_year': exam_year,          # 🔴 取考生所属年份，禁硬编码
            'k_used': None,
            'calc_at': timezone.now().isoformat(),
            'source': 'generator',
        }
        optimal_plan = []
        chosen_ids = []                 # 与 optimal_plan 同序，供 §4.5 重排取 Δ
        gradient_counts = {'rush': 0, 'stable': 0, 'safe': 0, 'pillow': 0}
        ungraded_count = 0
        seq_out = 0

        for i, j in zip(row_ind, col_ind):
            major = candidate_majors[j]
            gradient = gradients.get(major.id)   # 内核档位；None=未定档（VE人工/数据不足）

            if gradient in gradient_counts:
                gradient_counts[gradient] += 1
            else:
                ungraded_count += 1

            # 构建志愿项（B 方案 BE-2：统一 schema，键名与 rankapi 输出逐字段对齐）
            ac = major.admission_code
            university = ac.university
            y = int(ac.admission_year)
            combo = row_combo(major)
            d_y = year_map.get((combo, y))            # {Y} 当年行
            d_prev = year_map.get((combo, y - 1))     # {Y-1} 前一年行（🔴 旧代码从未取过）

            # 三年走势（志愿行详情抽屉用）：只取抽屉展示所需 5 项，禁把整行 AdmissionData 塞进方案
            hist_rows = []
            for _hy in (y, y - 1, y - 2):
                _dh = year_map.get((combo, _hy))
                if _dh is None:
                    continue
                hist_rows.append({
                    'admission_year': _hy,
                    'lowest_score': _dh.lowest_score,
                    'admission_rank': _dh.admission_rank,
                    'planned_enrollment': _dh.planned_enrollment,
                    'tuition_fee': _dh.tuition_fee,
                    'total_candidates': year_totals.get((major.candidate_type, _hy)),
                })

            ref_stats = {}
            ref_rank = calc_ref_rank(
                _pos_int(d_prev.admission_rank) if d_prev is not None else None,
                student.exam_type, major.candidate_type,
                y, 'rank', stats=ref_stats)
            ref_score = calc_ref_score(ref_rank, student.exam_type, major.candidate_type, y)
            if ref_score is None:
                ref_rank = None   # M5：ref_rank/ref_score 同生共死（分段表覆盖不到 ⇒ 成对落 null）
            if ref_basis['k_used'] is None:
                ref_basis['k_used'] = ref_stats.get('k_used')

            seq_out += 1
            plan_item = {
                'volunteer_index': seq_out,  # 志愿序号（空席后仍连续，从 1 开始）

                # 院校信息（🔴 project_code/project_name 为权威口径，禁再用 admission_code）
                'project_code': str(ac.project_code),
                'project_name': str(ac.project_name),
                'university_name': str(university.name),
                'province': str(university.region),
                'city': str(university.city),
                'city_type': self._get_city_type_label(university.city_type),
                'school_nature': self._get_school_nature_label(university.school_nature),
                'education_level': str(university.education_level) if university.education_level else None,

                # 专业信息
                'candidate_type': str(major.candidate_type),
                'candidate_type_display': str(major.get_candidate_type_display()),
                'major_category': str(major.major.major_category) if major.major else None,
                'major_code': str(major.major_code),   # 🔴 短码，禁拼接
                'major_name': str(major.major.major_name) if major.major else (str(major.major_direction) if major.major_direction else None),  # DATA-6a
                'major_direction': str(major.major_direction) if major.major_direction else None,
                'target_region': str(major.target_region) if major.target_region else None,

                # 招生计划与录取数据（plan_y={Y}；plan_prev/prev_*={Y-1}）
                'plan_y': str(d_y.planned_enrollment) if d_y is not None and d_y.planned_enrollment else None,
                'plan_prev': str(d_prev.planned_enrollment) if d_prev is not None and d_prev.planned_enrollment else None,
                'prev_highest': str(d_prev.highest_score) if d_prev is not None and d_prev.highest_score else None,
                'prev_lowest': str(d_prev.lowest_score) if d_prev is not None and d_prev.lowest_score else None,
                'prev_average': str(d_prev.average_score) if d_prev is not None and d_prev.average_score else None,
                'prev_rank': str(d_prev.admission_rank) if d_prev is not None and d_prev.admission_rank else None,

                # {Y} 参考数据（算法折算，见 core_data/services/ref_data.py）
                'ref_rank': ref_rank,
                'ref_score': ref_score,

                'tuition': self._parse_tuition_fee(d_y.tuition_fee) if d_y is not None else None,
                'remarks': str(d_y.remarks) if d_y is not None and d_y.remarks else None,

                # 审计/回查
                'admission_major_id': int(major.id),
                'admission_data_id': int(d_y.id) if d_y is not None else None,

                # 档位（band 供前端，gradient/gradient_label 供报告）
                'band': gradient,
                'gradient': gradient,
                'gradient_label': self._get_gradient_chinese_label(gradient),
                'score_gap': gaps.get(major.id),

                # 三年走势（同上；供工作台行详情抽屉）
                'history': hist_rows,
            }

            optimal_plan.append(plan_item)
            chosen_ids.append(major.id)

        # M4-3-OC-2 §4.5：志愿序号改按 Δ **升序**统一编号——🔴 打破「席位号＝档位」的硬绑定。
        #   业务依据：平行志愿按序号检索，越难录的越要填在前面；Δ 越小（考生相对越低）→ 越难 → 越靠前。
        #   🔴 `gradient` 字段不在此处重算（仍取上游判定结果），`gradient_distribution` 只统计计数，
        #      不受排序影响（词 §4.5 两条硬约束）。
        #   排序键 (Δ, major.id)：Δ 相同用 id 兜底 ⇒ 逐位可复现（沿用 OC-1 确定性纪律）；
        #   Δ=None（未定档/无数据）一律排末尾（判据 10）。
        #   🔴 仅在档位锚点真的算出 delta_safe_min 时重排：VE 全例 Δ=None 且本笔对 VE 零效果，
        #      若在此处改序会打乱 VE 方案 —— 判据 6b 要求 VE 逐条不变（§8 回退语义同源）。
        anchor_on = bool((tier_anchor or {}).get('enabled')) and \
            (tier_anchor or {}).get('delta_safe_min') is not None
        if anchor_on:
            keyed = sorted(
                zip([(gaps.get(mid) if gaps.get(mid) is not None else float('inf'), mid)
                     for mid in chosen_ids], optimal_plan),
                key=lambda x: (x[0][0], x[0][1]))
            for k, (_rank, item) in enumerate(keyed, start=1):
                item['volunteer_index'] = k

        # 按志愿序号排序
        optimal_plan.sort(key=lambda x: x['volunteer_index'])

        # 确保所有数值都是 Python 原生类型（用于 JSON 序列化）
        total_slots = len(optimal_plan)
        rush_count = int(gradient_counts['rush'])
        stable_count = int(gradient_counts['stable'])
        safe_count = int(gradient_counts['safe'])
        pillow_count = int(gradient_counts['pillow'])

        result = {
            'student_id': int(student.id),
            'student_name': student.name if student.name and student.name.strip() else DISPLAY_NAME_FALLBACK,  # 🔴 DATA-6c：空/纯空白⇒兜底走常量（strip 仅判空，不改写真实值，见判据 P5）；禁 str(None) 产出 'None'
            'exam_type': str(student.exam_type),
            'exam_type_display': str(student.get_exam_type_display()),
            'risk_preference': str(risk_preference),
            'optimal_plan': optimal_plan,
            'ref_basis': ref_basis,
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
                'pillow': {
                    'count': pillow_count,
                    'label': '垫',
                    'percentage': round(float(pillow_count) / total_slots * 100, 2) if total_slots > 0 else 0.0
                },
            },
            'ungraded_count': ungraded_count,  # M3-8：未定档数（VE人工定档/数据不足），计入 total_slots 不计入三档
            'total_slots': total_slots,
            'generated_at': None,  # 由视图层添加
            # BC-3 留痕：本方案生效的定档参数（可复现/可审计）；全 VE/未注入时为 None（读 settings 默认）
            'gradient_params_effective': effective_params,
            # 🔴 M4-3-OC-2 §4.6：档位锚点归因（y_ref/逐档 n·p40·pctile·eligible·reason/target_tier/
            #    delta_safe_min/degraded/anchor_weak/regraded）。缺此字段验收无法区分
            #    「评分形状变了」与「档位标签变了」，也无法判断结论是否落在 §3.6 已知边界上——
            #    词卡明文「缺此字段则验收无法归因，视为未完成」，故🔴 无论开关状态一律带出。
            'tier_anchor_debug': tier_anchor if tier_anchor is not None else self._tier_cfg_skeleton(),
        }

        logger.info("最终方案结果生成完成", extra={
            'plan_size': total_slots,
            'gradient_distribution': gradient_counts,
            'ungraded_count': ungraded_count,
            # M4-3-OC-2 留痕
            'target_tier': (tier_anchor or {}).get('target_tier'),
            'delta_safe_min': (tier_anchor or {}).get('delta_safe_min'),
            'degraded': (tier_anchor or {}).get('degraded'),
            'anchor_weak': (tier_anchor or {}).get('anchor_weak'),
            'renumber_by_delta': bool((tier_anchor or {}).get('enabled'))
                                 and (tier_anchor or {}).get('delta_safe_min') is not None,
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
            'safe': '保底',
            'pillow': '垫'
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
    def _candidate_window_signature(self, risk_preference, anchor_tag=None):
        """窗口策略指纹：mode:生效N档名:L{GK}/{VE}:gap{eq|raw}:tier…
        （OC-1 §3.4／OC-3 §3.2／GAP-1 §3.4／**OC-2 §4.6**）。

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
        # M4-3-OC-2 §4.6：tier 段。调用方（生成方案/参考数据）已先解析锚点 ⇒ 传入含 Y_ref 的完整 tag；
        # 未传时（如单测/探针直接调签名）退回「只含开关与 p_lo/d_safe」的 tag，仍保证改配置必失效。
        tier_seg = anchor_tag if anchor_tag is not None else self._anchor_tag(None)
        return "%s:%s:%s:%s:%s" % (
            cw.get('mode', 'soft'),
            (cw.get('band_by_risk') or {}).get(
                risk_preference, cw.get('default_risk', 'balanced')),
            lim_sig,
            gap_seg,
            tier_seg,
        )

    def _generate_cache_key(self, student_id, risk_preference, gradient_params=None,
                             anchor_tag=None):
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
        win_sig = self._candidate_window_signature(risk_preference, anchor_tag=anchor_tag)
        key_string = f"student:{student_id}:risk:{risk_preference}:gp:{params_part}:win:{win_sig}"
        key_hash = hashlib.md5(key_string.encode('utf-8')).hexdigest()
        # 明文考生段用于定向失效；rev 段让保存动作自动换键，无需全族扫描。
        rev = CacheManager.get_revision(f's{student_id}')
        cache_key = CacheManager.get_key('ai_analysis', 'plan',
                                          f'gen:s{student_id}:r{rev}:{key_hash}')
        logger.debug("生成方案缓存键", extra={'cache_key': cache_key, 'has_injected_params': bool(gradient_params)})
        return cache_key

    # 生成参考数据缓存键
    def _generate_reference_cache_key(self, student_id, gradient_params=None, anchor_tag=None):
        """生成参考数据缓存键（M3-8：注入参数参与键计算；OC-2：tier 段同方案键）"""
        import json as _json
        if gradient_params:
            params_part = _json.dumps(gradient_params, sort_keys=True, ensure_ascii=False, default=str)
        else:
            params_part = 'default'
        # M4-3-OC-1 §3.4：参考数据缓存键同样带窗口指纹（本方法无 risk ⇒ 用 default_risk）
        win_sig = self._candidate_window_signature(None, anchor_tag=anchor_tag)
        key_string = f"student:{student_id}:reference:gp:{params_part}:win:{win_sig}"
        key_hash = hashlib.md5(key_string.encode('utf-8')).hexdigest()
        # 中间态只随录取数据变化：数据版本号进键，导入后旧键自动 miss。
        rev = CacheManager.get_data_revision()
        cache_key = CacheManager.get_key('ai_analysis', 'plan', f'ref:r{rev}:{key_hash}')
        logger.debug("生成参考数据缓存键", extra={'cache_key': cache_key})
        return cache_key
