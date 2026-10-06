import logging
import pandas as pd
import numpy as np
from datetime import datetime
from typing import Dict, Optional
from core_data.models import AdmissionData, AdmissionMajorCode
from workflow.models import Student
from .ProfessionalIdentityMapper import ProfessionalIdentityMapper

logger = logging.getLogger(__name__)

class AdmissionFeatureEngineer:
    """
    录取概率预测特征工程

    负责提取和转换以下特征：
    1. 考生特征（位次、选科、分数等）
    2. 招生数据特征（历年录取统计）
    3. 时间场景特征（判断当年数据是否可用）
    """
    def __init__(self):
        self.current_year = datetime.now().year
        self.current_month = datetime.now().month
        logger.info("AdmissionFeatureEngineer 初始化完成", extra={
            'current_year': self.current_year,
            'current_month': self.current_month
        })

    def extract_student_features(self, student: Student) -> Dict:
        """
        提取考生特征

        Args:
            student: Student 对象

        Returns:
            考生特征字典
        """
        logger.debug("开始提取考生特征", extra={'student_id': student.id})
        features = {
            'rank': self._parse_value(student.rank),
            'score': self._parse_value(student.score),
            'exam_type': student.exam_type,
            'candidate_type': student.candidate_type,
            'admission_year': student.admission_year,
            'gender': 1 if student.gender == 'M' else 0,
        }

        # 计算分数与批次线的差值（待实现批次线数据后补充）
        features['score_margin'] = self._calculate_score_margin(
            features['score'],
            student.exam_type,
            student.candidate_type
        )

        # 位次标准化（取对数缓解数量级差异）
        if features['rank'] and features['rank'] > 0:
            features['log_rank'] = np.log10(features['rank'])
        else:
            features['log_rank'] = None

        logger.debug("考生特征提取完成", extra={
            'has_rank': features['rank'] is not None,
            'has_score': features['score'] is not None,
            'exam_type': features['exam_type'],
            'candidate_type': features['candidate_type']
        })
        return features

    def extract_major_features(self, admission_major: AdmissionMajorCode, year: int = None) -> Dict:
        """
        提取招生专业特征

        Args:
            admission_major: AdmissionMajorCode 对象
            year: 招生年份（可选，默认为当前年份）

        Returns:
            专业特征字典
        """
        logger.debug("开始提取专业招生特征", extra={
            'admission_major_id': admission_major.id,
            'year': year
        })
        if year is None:
            year = self.current_year

        # 通过 admission_code 间接获取 university
        university = admission_major.admission_code.university
        major = admission_major.major

        features = {
            'university_id': university.id,
            'major_id': major.id if major else None,
            'university_region': university.region,
            'university_city': university.city,
            'university_type': self._encode_university_type(university),
            'major_category': major.major_category if major else None,
            'exam_type': admission_major.admission_code.exam_type,
            'candidate_type': admission_major.candidate_type,
        }

        # 动态计算招生类型特征（使用身份映射器）
        try:
            identity = ProfessionalIdentityMapper.get_or_compute_identity(
                admission_major, 
                use_cache=True
            )
            
            if identity['program_type']:
                features['program_type'] = identity['program_type']
            
            # 添加身份 ID 特征
            features['identity_university_id'] = identity['university_id']
            features['identity_major_id'] = identity['major_catalog_id']
            
        except Exception as e:
            logger.warning("计算专业身份失败，将使用降级处理", extra={'error': str(e)})
            features['program_type'] = ''

        # 获取历年录取统计数据
        historical_stats = self._get_historical_stats(admission_major, year)
        features.update(historical_stats)

        # 获取当年招生计划
        plan_features = self._get_current_plan(admission_major, year)
        features.update(plan_features)

        logger.debug("专业招生特征提取完成", extra={
            'has_historical_stats': any(v is not None for v in historical_stats.values()),
            'current_plan': plan_features.get('current_plan'),
            'is_estimated': plan_features.get('is_estimated', False)
        })
        return features

    def extract_scenario_features(self, exam_type: str, admission_year: int) -> Dict:
        """
        提取时间场景特征

        Args:
            exam_type: 考试类型（'GK'或'VE'）
            admission_year: 招生年份

        Returns:
            场景特征字典，标识当年数据是否可用
        """
        logger.debug("开始提取时间场景特征", extra={
            'exam_type': exam_type,
            'admission_year': admission_year
        })

        data_available = self._is_current_year_data_available(exam_type, admission_year)

        features = {
            'scenario': 1 if data_available else 2,
            'current_month': self.current_month,
            'is_current_year': admission_year == self.current_year,
            'data_completeness': 1.0 if data_available else 0.7,  # 数据完整度系数
        }

        # 时间衰减因子（距离招生季越近，数据越可靠）
        if exam_type == 'GK':
            # 高考：6 月考试，7-8 月填报
            months_to_decision = max(0, 7 - self.current_month)
        else:
            # 高职分类：4 月考试并填报
            months_to_decision = max(0, 4 - self.current_month)

        features['time_decay'] = 1.0 / (1.0 + 0.1 * months_to_decision)

        logger.debug("时间场景特征提取完成", extra={
            'data_available': data_available,
            'time_decay': features['time_decay'],
            'scenario': features['scenario']
        })
        return features

    def build_feature_vector(self, student: Student, admission_major: AdmissionMajorCode, year: int = None) -> Optional[pd.DataFrame]:
        """
        构建完整的特征向量（用于模型输入）

        Args:
            student: Student 对象
            admission_major: AdmissionMajorCode 对象
            year: 招生年份

        Returns:
            DataFrame 格式的特征向量，失败返回 None
        """
        logger.info("开始构建特征向量", extra={
            'student_id': student.id,
            'admission_major_id': admission_major.id,
            'year': year or self.current_year
        })

        try:
            # 提取各类特征
            student_feats = self.extract_student_features(student)
            major_feats = self.extract_major_features(admission_major, year)
            scenario_feats = self.extract_scenario_features(student.exam_type, year or self.current_year)

            # 合并特征
            all_features = {**student_feats, **major_feats, **scenario_feats}

            # 转换为 DataFrame（单行）
            feature_df = pd.DataFrame([all_features])

            # 特征编码和填充
            feature_df = self._encode_categorical_features(feature_df)
            feature_df = self._fill_missing_values(feature_df)

            logger.info("特征向量构建成功", extra={
                'feature_count': len(all_features),
                'final_shape': feature_df.shape
            })
            return feature_df

        except Exception as e:
            logger.error("构建特征向量失败", exc_info=True, extra={
                'student_id': student.id,
                'admission_major_id': admission_major.id
            })
            return None

    # 解析数值型字段（处理字符串和 None）
    def _parse_value(self, value) -> Optional[float]:
        if value is None or value == '':
            return None
        try:
            return float(value)
        except (ValueError, TypeError):
            return None

    # 计算分数与批次线的差值
    def _calculate_score_margin(self, score, exam_type, candidate_type) -> Optional[float]:
        # TODO: 待接入批次线数据后实现
        # 临时返回 None，后续接入 batch_cutoff_score 表
        logger.debug("计算分数与批次线差值", extra={
            'score': score,
            'exam_type': exam_type,
            'candidate_type': candidate_type
        })
        return None

    # 编码院校类型
    def _encode_university_type(self, university) -> int:
        type_map = {
            '985': 3,
            '211': 2,
            '双一流': 2,
            '公办': 1,
            '民办': 0,
        }
        result = type_map.get(university.city_type, 0)
        logger.debug("院校类型编码完成", extra={
            'university_name': university.name,
            'city_type': university.city_type,
            'encoded_value': result
        })
        return result

    def _get_historical_stats(self, admission_major: AdmissionMajorCode, year: int) -> Dict:
        """
        获取历年录取统计特征

        返回：
        - 平均最低分
        - 平均位次
        - 位次标准差
        - 录取人数趋势
        """
        logger.debug("开始查询历史录取统计数据", extra={
            'admission_major_id': admission_major.id,
            'year': year
        })

        historical_data = AdmissionData.objects.filter(
            admission_major=admission_major,
            admission_major__admission_code__admission_year__lt=year
        ).order_by('-admission_major__admission_code__admission_year')[:5]

        if not historical_data.exists():
            logger.debug("未找到历史录取数据", extra={
                'admission_major_id': admission_major.id
            })
            return {
                'avg_lowest_score': None,
                'avg_admission_rank': None,
                'std_admission_rank': None,
                'plan_trend': 0,
            }

        lowest_scores = [self._parse_value(d.lowest_score) for d in historical_data if d.lowest_score]
        ranks = [self._parse_value(d.admission_rank) for d in historical_data if d.admission_rank]
        plans = [self._parse_value(d.planned_enrollment) for d in historical_data if d.planned_enrollment]

        result = {
            'avg_lowest_score': np.mean(lowest_scores) if lowest_scores else None,
            'avg_admission_rank': np.mean(ranks) if ranks else None,
            'std_admission_rank': np.std(ranks) if len(ranks) > 1 else None,
            'plan_trend': (plans[-1] - plans[0]) / len(plans) if len(plans) > 1 else 0,
        }

        logger.debug("历史录取数据统计完成", extra={
            'count': len(historical_data),
            'has_avg_score': result['avg_lowest_score'] is not None,
            'has_avg_rank': result['avg_admission_rank'] is not None
        })
        return result

    def _get_current_plan(self, admission_major: AdmissionMajorCode, year: int) -> Dict:
        """
        获取当年招生计划特征

        场景 1：当年数据可用时，从数据库读取
        场景 2：当年数据不可用时，使用去年数据*浮动系数
        """
        logger.debug("开始获取当年招生计划", extra={
            'admission_major_id': admission_major.id,
            'year': year
        })

        current_plan = AdmissionData.objects.filter(
            admission_major=admission_major,
            admission_major__admission_code__admission_year=year
        ).first()

        if current_plan and current_plan.planned_enrollment:
            result = {
                'current_plan': self._parse_value(current_plan.planned_enrollment),
                'is_estimated': False,
            }
            logger.debug("命中当年招生计划数据", extra=result)
            return result
        else:
            # 使用去年数据估算
            last_year_plan = AdmissionData.objects.filter(
                admission_major=admission_major,
                admission_major__admission_code__admission_year=year - 1
            ).first()

            estimated_plan = None
            if last_year_plan and last_year_plan.planned_enrollment:
                # 默认上浮 5%
                estimated_plan = self._parse_value(last_year_plan.planned_enrollment) * 1.05

            result = {
                'current_plan': estimated_plan,
                'is_estimated': True,
            }
            logger.warning("未找到当年招生计划，使用估算值", extra=result)
            return result

    def _is_current_year_data_available(self, exam_type: str, admission_year: int) -> bool:
        """
        判断当年数据是否可用

        规则：
        - 高职分类：当年 4 月起可用
        - 普通高考：当年 7 月起可用
        """
        if admission_year != self.current_year:
            available = False
        else:
            if exam_type == 'VE':
                available = self.current_month >= 4
            elif exam_type == 'GK':
                available = self.current_month >= 7
            else:
                available = False

        logger.debug("判断当年数据可用性", extra={
            'exam_type': exam_type,
            'admission_year': admission_year,
            'current_year': self.current_year,
            'current_month': self.current_month,
            'available': available
        })
        return available

    # 类别特征编码
    def _encode_categorical_features(self, df: pd.DataFrame) -> pd.DataFrame:
        # 考试类型编码
        if 'exam_type' in df.columns:
            df['exam_type_encoded'] = df['exam_type'].map({'GK': 1, 'VE': 0}).fillna(0).astype(int)
            df.drop('exam_type', axis=1, inplace=True)

        # 考生类别编码（使用哈希映射到有限范围）
        if 'candidate_type' in df.columns:
            candidate_mapping = {
                'WL': 1, 'LS': 2,  # 高考
                'GS': 3, 'NL': 4, 'XM': 5, 'FY': 6, 'TM': 7, 'ZZ': 8,
                'DG': 9, 'DZ': 10, 'HG': 11, 'MZ': 12, 'FZ': 13, 'SP': 14,
                'QC': 15, 'GD': 16, 'TD': 17, 'HY': 18, 'CP': 19, 'YW': 20,
                'XS': 21, 'CJ': 22, 'SM': 23, 'WG': 24, 'LY': 25, 'CY': 26,
                'MS': 27, 'YY': 28, 'GB': 29, 'TY': 30, 'JY': 31, 'BG': 32,
                'GG': 33, 'SW': 34, 'TJ': 35, 'HX': 36, 'JX': 37, 'XX': 38,
                'JG': 39, 'BY': 40
            }
            df['candidate_type_encoded'] = df['candidate_type'].map(candidate_mapping).fillna(0).astype(int)
            df.drop('candidate_type', axis=1, inplace=True)

        # 招生类型特征编码
        if 'program_type' in df.columns:
            program_type_mapping = {
                '': 0,  # 普通类
                '高本贯通': 1,
                '闽台合作': 2,
                '中外合作': 3,
                '面向南平': 4,
                '面向泉州': 4,
                '定向专业': 5,
                '定向专业，高本贯通': 5,
                '公费师范，福州': 5,
                '公费师范，龙岩': 5,
                '公费师范，南平': 5,
                '公费师范，宁德': 5,
                '公费师范，泉州': 5,
                '公费师范，三明': 5,
                '公费师范，漳州': 5,
                '国有林场定向，龙岩市': 5,
                '国有林场定向，宁德市': 5,
                '国有林场定向，泉州市': 5,
                '乡镇林业站定向，光泽县': 5,
                '乡镇林业站定向，建瓯市': 5,
                '乡镇林业站定向，将乐县': 5,
                '乡镇林业站定向，宁化县': 5,
                '乡镇林业站定向，平和县': 5,
                '乡镇林业站定向，邵武市': 5,
                '乡镇林业站定向，顺昌县': 5,
                '乡镇林业站定向，松溪县': 5,
                '乡镇林业站定向，泰宁县': 5,
                '乡镇林业站定向，武夷山市': 5,
                '乡镇林业站定向，新罗区': 5,
                '乡镇林业站定向，延平区': 5,
                '乡镇林业站定向，尤溪县': 5,
                '乡镇林业站定向，政和县': 5,
            }
            # 使用 get 方法处理未知值
            df['program_type_encoded'] = df['program_type'].apply(
                lambda x: program_type_mapping.get(x, 6)  # 6 表示其他特殊类型
            ).fillna(0).astype(int)
            df.drop('program_type', axis=1, inplace=True)

        # university_region 编码（地区编码）
        if 'university_region' in df.columns:
            unique_regions = df['university_region'].dropna().unique()
            region_mapping = {region: idx + 1 for idx, region in enumerate(unique_regions)}
            df['region_encoded'] = df['university_region'].map(region_mapping).fillna(0).astype(int)
            df.drop('university_region', axis=1, inplace=True)

        # university_city 编码
        if 'university_city' in df.columns:
            unique_cities = df['university_city'].dropna().unique()
            city_mapping = {city: idx + 1 for idx, city in enumerate(unique_cities)}
            df['city_encoded'] = df['university_city'].map(city_mapping).fillna(0).astype(int)
            df.drop('university_city', axis=1, inplace=True)

        # major_category 编码（专业类别）
        if 'major_category' in df.columns:
            unique_categories = df['major_category'].dropna().unique()
            category_mapping = {cat: idx + 1 for idx, cat in enumerate(unique_categories)}
            df['major_category_encoded'] = df['major_category'].map(category_mapping).fillna(0).astype(int)
            df.drop('major_category', axis=1, inplace=True)

        # 确保 ID 类字段是整数
        for col in ['university_id', 'major_id']:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors='coerce').fillna(0).astype(int)

        logger.debug("完成分类特征编码", extra={
            'input_shape': df.shape[0],
            'feature_count': df.shape[1]
        })
        return df

    # 填充缺失值
    def _fill_missing_values(self, df: pd.DataFrame) -> pd.DataFrame:
        logger.debug("开始填充缺失值", extra={'shape_before': df.shape})

        # 确保所有列都是数值类型
        for col in df.columns:
            if df[col].dtype == 'object':
                # 如果是 object 类型，尝试转换为数值
                df[col] = pd.to_numeric(df[col], errors='coerce')
        
        # 数值型特征用中位数填充
        numeric_cols = df.select_dtypes(include=[np.number]).columns
        missing_info = {}
        for col in numeric_cols:
            if df[col].isnull().any():
                median_val = df[col].median() if len(df[col].dropna()) > 0 else 0
                missing_info[col] = {
                    'missing_count': df[col].isnull().sum(),
                    'median_filled': median_val
                }
                df[col] = df[col].fillna(median_val)

        logger.debug("缺失值填充完成", extra={
            'missing_fields': dict(missing_info),
            'shape_after': df.shape
        })
        return df