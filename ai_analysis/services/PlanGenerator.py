from common.utils.CacheManager import CacheManager
from django.conf import settings
from scipy.optimize import linear_sum_assignment
from core_data.models import AdmissionMajorCode, AdmissionData
from .ProbabilityPredictor import AdmissionProbabilityPredictor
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
        self.predictor = AdmissionProbabilityPredictor()
        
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
                'total_slots': int, 'success_rate': float,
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

        # 获取候选院校列表
        candidate_majors = self._get_candidate_majors(student, preferences)
        logger.info("完成候选专业筛选", extra={'candidate_count': len(candidate_majors)})

        if len(candidate_majors) == 0:
            logger.warning("未找到符合条件的招生专业", extra={'student_id': student.id})
            raise ValueError("未找到符合条件的招生专业")

        # 一次预测：概率(兼容)/梯度(分差内核)/Δ/生效参数留痕
        probabilities, gradients, gaps, effective_params = self._predict_all_probabilities(
            student, candidate_majors, gradient_params)
        logger.info("完成所有候选专业档位计算", extra={'predicted_count': len(probabilities)})

        # 构建代价矩阵（分差口径）
        cost_matrix = self._build_cost_matrix(
            student,
            candidate_majors,
            probabilities,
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
            probabilities,
            gradients,
            gaps,
            optimal_assignment,
            risk_preference,
            effective_params,
        )
        logger.info("志愿方案生成成功", extra={
            'plan_size': len(result['optimal_plan']),
            'success_rate': result['success_rate']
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
        candidate_majors = self._get_candidate_majors(student, preferences)
        logger.info("完成候选专业筛选", extra={'candidate_count': len(candidate_majors)})

        if len(candidate_majors) == 0:
            logger.warning("无符合条件的候选专业", extra={'student_id': student.id})
            return []

        # 一次预测：概率(兼容)/梯度(分差内核)/Δ/生效参数留痕
        probabilities, gradients, gaps, _effective = self._predict_all_probabilities(
            student, candidate_majors, gradient_params)
        logger.info("完成所有候选专业档位计算", extra={'predicted_count': len(probabilities)})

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
                    'major_name': str(major.major.major_name) if major.major else str(major.major_direction),  # 专业名称
                    'major_direction': str(major.major_direction) if major.major_direction else None,  # 专业方向
                    
                    # 招生计划
                    'planned_enrollment': int(admission_data.planned_enrollment) if admission_data and admission_data.planned_enrollment else None,
                    
                    # 历年录取数据（近三年）
                    'historical_data': self._get_historical_data(major),
                    
                    # 当年参考数据
                    'reference_rank': int(admission_data.admission_rank) if admission_data and admission_data.admission_rank else None,  # 参考位次
                    'tuition_fee': self._parse_tuition_fee(admission_data.tuition_fee) if admission_data else None,  # 收费标准
                    'remarks': str(admission_data.remarks) if admission_data and admission_data.remarks else None,  # 备注
                    
                    # 录取概率（兼容字段）与 M3-8 分差档位
                    'probability': float(probabilities.get(major.id, 0.0)),
                    'gradient': gradients.get(major.id),
                    'gradient_label': self._get_gradient_chinese_label(gradients.get(major.id)),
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

        # 按录取概率降序排序
        reference_data.sort(key=lambda x: x['probability'] or 0.0, reverse=True)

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

    def _get_candidate_majors(self, student, preferences):
        """
        筛选候选招生专业
        
        过滤条件：
        - 考试类型匹配
        - 考生类别匹配
        - 地域偏好（如有）
        - 专业偏好（如有）
        """
        logger.info("开始筛选候选专业", extra={
            'student_id': student.id,
            'exam_type': student.exam_type,
            'candidate_type': student.candidate_type,
            'has_preferences': bool(preferences)
        })

        # 基础过滤：考试类型和年份
        queryset = AdmissionMajorCode.objects.filter(
            admission_code__exam_type=student.exam_type,
            admission_code__admission_year=student.admission_year,
            candidate_type=student.candidate_type
        )

        # 地域偏好过滤
        if preferences.get('preferred_regions'):
            preferred_provinces = preferences['preferred_regions'].get('provinces', [])
            if preferred_provinces:
                logger.debug("应用地域偏好过滤", extra={'provinces': preferred_provinces})
                queryset = queryset.filter(
                    admission_code__university__region__in=preferred_provinces
                )

        # 限制候选数量（避免计算量过大）
        # 高职分类考试最多 200 个，普通高考最多 500 个
        max_limit = 500 if student.exam_type == 'GK' else 200
        queryset = queryset.select_related(
            'admission_code',
            'admission_code__university',
            'major'
        )[:max_limit]

        result = list(queryset)
        logger.info("候选专业筛选完成", extra={'result_count': len(result), 'max_limit': max_limit})
        return result

    # 批量预测所有候选专业的录取概率
    def _predict_all_probabilities(self, student, candidate_majors, gradient_params=None):
        """
        批量计算所有候选专业的档位与分差（M3-8：一次预测同时收集 概率/梯度/Δ/生效参数留痕）

        Returns:
            tuple: (probabilities, gradients, gaps, effective_params)
        """
        logger.info("开始批量录取档位计算", extra={
            'student_id': student.id,
            'candidate_count': len(candidate_majors)
        })

        probabilities, gradients, gaps = {}, {}, {}
        effective_params = None
        success_count = fail_count = 0

        for major in candidate_majors:
            try:
                pred_result = self.predictor.predict(student, major, gradient_params=gradient_params)
                prob = pred_result.get('probability')
                probabilities[major.id] = float(prob) if prob is not None else 0.0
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
                probabilities[major.id] = 0.0
                gradients[major.id] = None
                gaps[major.id] = None
                fail_count += 1

        logger.info("批量档位计算完成", extra={
            'success_count': success_count,
            'fail_count': fail_count,
            'total_count': len(candidate_majors)
        })
        return probabilities, gradients, gaps, effective_params

    def _build_cost_matrix(self, student, candidate_majors, probabilities, gradients, gaps,
                           preferences, risk_preference, effective_gap_ranges=None):
        """
        构建代价矩阵（M3-8 口径：梯度适配度使用分差 fit；probability 不参与定档）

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
    def _generate_result(self, student, candidate_majors, probabilities, gradients, gaps,
                         assignment, risk_preference, effective_params=None):
        """
        生成最终志愿方案结果（M3-8：梯度/分差来自等效分分差内核；probability 为兼容字段）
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
            prob = probabilities.get(major.id, 0.0)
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
                'major_name': str(major.major.major_name) if major.major else str(major.major_direction),
                'major_direction': str(major.major_direction) if major.major_direction else None,

                # 招生计划和录取数据
                'planned_enrollment': int(admission_data.planned_enrollment) if admission_data and admission_data.planned_enrollment else None,
                'reference_rank': int(admission_data.admission_rank) if admission_data and admission_data.admission_rank else None,
                'tuition_fee': self._parse_tuition_fee(admission_data.tuition_fee) if admission_data else None,
                'remarks': str(admission_data.remarks) if admission_data and admission_data.remarks else None,

                # 预测数据（probability 为兼容字段；业务决策以 gradient 为准——M3-8/Q9）
                'probability': float(round(prob, 4)),
                'gradient': gradient,
                'gradient_label': self._get_gradient_chinese_label(gradient),
                'score_gap': gaps.get(major.id),  # 代表分差Δ（可空；供前端/审计展示）
            }

            optimal_plan.append(plan_item)

        # 按志愿序号排序
        optimal_plan.sort(key=lambda x: x['volunteer_index'])

        # 计算预估成功率（兼容展示：仍基于 probability，非业务决策依据）
        success_rate = self._calculate_success_rate(optimal_plan)
        logger.debug("预估成功率计算完成", extra={'success_rate': success_rate})

        # 确保所有数值都是 Python 原生类型（用于 JSON 序列化）
        total_slots = len(optimal_plan)
        rush_count = int(gradient_counts['rush'])
        stable_count = int(gradient_counts['stable'])
        safe_count = int(gradient_counts['safe'])

        result = {
            'student_id': int(student.id),
            'student_name': str(student.name),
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
            'success_rate': round(float(success_rate), 4),
            'generated_at': None,  # 由视图层添加
            # BC-3 留痕：本方案生效的定档参数（可复现/可审计）；全 VE/未注入时为 None（读 settings 默认）
            'gradient_params_effective': effective_params,
        }

        logger.info("最终方案结果生成完成", extra={
            'plan_size': total_slots,
            'success_rate': success_rate,
            'gradient_distribution': gradient_counts,
            'ungraded_count': ungraded_count
        })
        return result

    # 根据概率获取梯度标签
    # 取梯度标签（M3-8：档位由内核分差法产出，本函数不再按概率判档）
    def _get_gradient_label(self, probability, thresholds=None, gradient=None):
        """
        【M3-8 / Q9 口径统一】不再使用概率阈值判档。
        probability / thresholds 参数仅为历史调用签名兼容保留，已不参与决策；
        实际档位由调用方传入的内核结果 gradient（'rush'/'stable'/'safe'）给出，缺失时 None（未定档）。
        """
        return gradient if gradient in ('rush', 'stable', 'safe') else None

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

    def _calculate_success_rate(self, optimal_plan):
        """
        计算预估成功率
        简化算法：1 - 所有志愿都失败的概率

        Args:
            optimal_plan: 最优方案列表

        Returns:
            float: 预估成功率（0-1）
        """
        logger.debug("开始计算预估成功率", extra={'plan_size': len(optimal_plan)})

        if not optimal_plan:
            logger.warning("空方案，预估成功率为 0")
            return 0.0

        # 假设各志愿录取独立（简化假设）
        all_fail_probability = 1.0
        for item in optimal_plan:
            fail_prob = 1.0 - item['probability']
            all_fail_probability *= fail_prob

        success_rate = 1.0 - all_fail_probability
        logger.info("预估成功率计算完成", extra={'success_rate': success_rate})
        return success_rate

    # 生成缓存键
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
        key_string = f"student:{student_id}:risk:{risk_preference}:gp:{params_part}"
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
        key_string = f"student:{student_id}:reference:gp:{params_part}"
        key_hash = hashlib.md5(key_string.encode('utf-8')).hexdigest()
        cache_key = CacheManager.get_key('ai_analysis', 'plan', f'ref:{key_hash}')
        logger.debug("生成参考数据缓存键", extra={'cache_key': cache_key})
        return cache_key