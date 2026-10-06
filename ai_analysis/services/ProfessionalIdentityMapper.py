from django.core.cache import cache, caches
from typing import Dict, List, Optional
from core_data.models import AdmissionMajorCode
import hashlib
import re
import logging

logger = logging.getLogger(__name__)

class ProfessionalIdentityMapper:
    """
    专业身份映射器（无模型版本）

    核心逻辑：
    1. 同一院校 + 同一招生类型 + 同一专业目录 + 同一考生类别 = 同一专业身份
    2. 招生类型从招生代码名称中提取（高本贯通、中外合作等）
    3. 自动处理院校更名（基于院校 ID）
    4. 忽略招生代码和专业代码的年度变化
    """

    # 缓存前缀
    CACHE_PREFIX = 'ai_analysis:identity_mapper:'

    # 缓存过期时间（秒）
    CACHE_TIMEOUT = 3600  # 1 小时

    # 招生类型关键词列表
    PROGRAM_TYPE_KEYWORDS = [
        '闽台合作', '中外合作', '定向专业', '高本贯通',
        '定向专业，高本贯通', '面向南平', '面向泉州',
        '公费师范，福州',
        '公费师范，龙岩',
        '公费师范，南平',
        '公费师范，宁德',
        '公费师范，泉州',
        '公费师范，三明',
        '公费师范，漳州',
        '国有林场定向，龙岩市',
        '国有林场定向，宁德市',
        '国有林场定向，泉州市',
        '乡镇林业站定向，光泽县',
        '乡镇林业站定向，建瓯市',
        '乡镇林业站定向，将乐县',
        '乡镇林业站定向，宁化县',
        '乡镇林业站定向，平和县',
        '乡镇林业站定向，邵武市',
        '乡镇林业站定向，顺昌县',
        '乡镇林业站定向，松溪县',
        '乡镇林业站定向，泰宁县',
        '乡镇林业站定向，武夷山市',
        '乡镇林业站定向，新罗区',
        '乡镇林业站定向，延平区',
        '乡镇林业站定向，尤溪县',
        '乡镇林业站定向，政和县',
    ]

    @classmethod
    def _extract_program_type(cls, project_name: str) -> str:
        """
        从招生代码名称中提取招生类型特征

        Args:
            project_name: 招生代码名称

        Returns:
            招生类型特征字符串，空字符串表示普通类
        """
        logger.debug("开始提取招生类型", extra={'project_name': project_name})

        if not project_name:
            logger.info("招生代码名称为空，返回普通类", extra={'project_name': project_name})
            return ''

        # 提取括号内容（支持中文括号和英文括号）
        patterns = [r'[（\(]([^)）]+)[)）]']

        for pattern in patterns:
            matches = re.findall(pattern, project_name)
            if matches:
                # 检查是否包含关键词
                for match in matches:
                    match = match.strip()
                    for keyword in cls.PROGRAM_TYPE_KEYWORDS:
                        if keyword in match:
                            logger.info("匹配到预定义招生类型关键词", extra={'keyword': keyword, 'match': match})
                            return keyword

                # 如果括号内有关键词但未匹配到预定义列表，返回第一个匹配
                result = matches[0].strip()
                logger.info("使用非标准招生类型", extra={'type': result})
                return result

        # 检查名称中是否直接包含关键词（无括号）
        for keyword in cls.PROGRAM_TYPE_KEYWORDS:
            if keyword in project_name:
                logger.info("在名称中直接匹配到招生类型关键词", extra={'keyword': keyword})
                return keyword

        # 默认为普通类
        logger.debug("未识别到特殊招生类型，视为普通类")
        return ''

    @classmethod
    def get_identity_hash(
        cls,
        university_id: int,
        major_catalog_id: Optional[int],
        candidate_type: str,
        program_type: str = '',
        major_direction: str = ''
    ) -> str:
        """
        计算专业身份哈希

        Args:
            university_id: 院校 ID
            major_catalog_id: 专业目录 ID
            candidate_type: 考生类别
            program_type: 招生类型特征（可选）
            major_direction: 专业方向（可选）

        Returns:
            SHA256 哈希值（64 位十六进制）
        """
        logger.debug("开始计算专业身份哈希", extra={
            'university_id': university_id,
            'major_catalog_id': major_catalog_id,
            'candidate_type': candidate_type,
            'program_type': program_type,
            'major_direction': major_direction
        })

        key_str = f"{university_id}:{major_catalog_id or ''}:{candidate_type}:{program_type}:{major_direction}"
        hash_value = hashlib.sha256(key_str.encode('utf-8')).hexdigest()
        
        logger.info("专业身份哈希计算完成", extra={'hash_value': hash_value})
        return hash_value

    @classmethod
    def get_admission_major_identity(cls, admission_major: AdmissionMajorCode) -> Dict:
        """
        获取招生专业的身份标识（动态计算）

        Args:
            admission_major: AdmissionMajorCode 对象

        Returns:
            身份标识字典：
            {
                'university_id': int,
                'major_catalog_id': int|None,
                'candidate_type': str,
                'program_type': str,
                'major_direction': str,
                'identity_hash': str,
            }
        """
        logger.info("开始获取招生专业身份", extra={'admission_major_id': admission_major.id})

        # 安全检查
        if not hasattr(admission_major, 'admission_code') or not admission_major.admission_code:
            logger.error("AdmissionMajorCode 未关联 admission_code", extra={'admission_major_id': admission_major.id})
            raise ValueError("AdmissionMajorCode 未关联 admission_code")

        university_id = admission_major.admission_code.university_id
        major_catalog_id = admission_major.major_id if admission_major.major else None
        candidate_type = admission_major.candidate_type
        program_type = cls._extract_program_type(admission_major.admission_code.project_name)
        major_direction = admission_major.major_direction or ''

        identity_hash = cls.get_identity_hash(
            university_id,
            major_catalog_id,
            candidate_type,
            program_type,
            major_direction
        )

        result = {
            'university_id': university_id,
            'major_catalog_id': major_catalog_id,
            'candidate_type': candidate_type,
            'program_type': program_type,
            'major_direction': major_direction,
            'identity_hash': identity_hash,
        }

        logger.info("招生专业身份获取成功", extra={'identity_hash': identity_hash})
        return result

    @classmethod
    def group_by_identity(cls, admission_majors: List[AdmissionMajorCode]) -> Dict[str, Dict]:
        """
        按专业身份分组

        Args:
            admission_majors: AdmissionMajorCode 列表

        Returns:
            以 identity_hash 为键的分组字典：
            {
                'hash1': {
                    'identity': {...},
                    'admission_majors': [obj1, obj2, ...]
                },
                ...
            }
        """
        logger.info("开始按专业身份分组", extra={'total_count': len(admission_majors)})

        groups = {}
        processed_count = 0
        skipped_count = 0

        for am in admission_majors:
            try:
                identity = cls.get_admission_major_identity(am)
                identity_hash = identity['identity_hash']

                if identity_hash not in groups:
                    groups[identity_hash] = {
                        'identity': identity,
                        'admission_majors': [],
                        'years': set()
                    }

                groups[identity_hash]['admission_majors'].append(am)

                # 记录年份
                if hasattr(am, 'admission_code') and am.admission_code:
                    groups[identity_hash]['years'].add(am.admission_code.admission_year)

                processed_count += 1

            except Exception as e:
                logger.warning("处理招生专业时出错，已跳过", exc_info=True, extra={
                    'admission_major_id': getattr(am, 'id', 'unknown'),
                    'error': str(e)
                })
                skipped_count += 1

        # 将 set 转换为 list 以便序列化
        for group in groups.values():
            group['years'] = sorted(list(group['years']))

        logger.info("专业身份分组完成", extra={
            'group_count': len(groups),
            'processed_count': processed_count,
            'skipped_count': skipped_count
        })
        return groups

    @classmethod
    def get_cross_year_identities(cls, exam_type: str, min_years: int = 2) -> List[Dict]:
        """
        获取跨年度专业身份列表

        Args:
            exam_type: 考试类型（'GK'或'VE'）
            min_years: 最少涵盖的年数

        Returns:
            跨年度专业身份列表
        """
        logger.info("开始获取跨年度专业身份", extra={'exam_type': exam_type, 'min_years': min_years})

        # 查询所有相关专业
        admission_majors = AdmissionMajorCode.objects.filter(
            admission_code__exam_type=exam_type
        ).select_related(
            'admission_code',
            'admission_code__university',
            'major'
        )

        logger.debug("查询到候选专业数量", extra={'count': admission_majors.count()})

        # 按身份分组
        grouped = cls.group_by_identity(admission_majors)
        logger.debug("完成专业身份分组", extra={'group_count': len(grouped)})

        # 筛选跨年度的身份
        cross_year_identities = []
        for identity_hash, group_data in grouped.items():
            if len(group_data['years']) >= min_years:
                cross_year_identities.append({
                    'identity_hash': identity_hash,
                    'identity': group_data['identity'],
                    'years': group_data['years'],
                    'count': len(group_data['admission_majors']),
                })

        # 按年份数降序排序
        cross_year_identities.sort(key=lambda x: len(x['years']), reverse=True)

        logger.info("跨年度专业身份获取完成", extra={
            'result_count': len(cross_year_identities),
            'min_years': min_years
        })
        return cross_year_identities

    @classmethod
    def get_cached_identity(cls, admission_major_id: int) -> Optional[Dict]:
        """
        从缓存获取专业身份（如果存在）

        Args:
            admission_major_id: AdmissionMajorCode ID

        Returns:
            身份标识字典，不存在返回 None
        """
        cache_key = f"{cls.CACHE_PREFIX}major:{admission_major_id}"
        cached_data = cache.get(cache_key)
        
        if cached_data:
            logger.debug("缓存命中", extra={'cache_key': cache_key, 'admission_major_id': admission_major_id})
        else:
            logger.debug("缓存未命中", extra={'cache_key': cache_key, 'admission_major_id': admission_major_id})
            
        return cached_data

    @classmethod
    def set_cached_identity(cls, admission_major_id: int, identity: Dict, timeout: int = None):
        """
        缓存专业身份

        Args:
            admission_major_id: AdmissionMajorCode ID
            identity: 身份标识字典
            timeout: 缓存超时时间（秒），默认使用类常量
        """
        cache_key = f"{cls.CACHE_PREFIX}major:{admission_major_id}"
        
        logger.debug("准备写入缓存", extra={
            'cache_key': cache_key,
            'admission_major_id': admission_major_id,
            'timeout': timeout or cls.CACHE_TIMEOUT
        })
        
        cache.set(cache_key, identity, timeout=timeout or cls.CACHE_TIMEOUT)
        logger.info("成功写入专业身份缓存", extra={'cache_key': cache_key})

    @classmethod
    def get_or_compute_identity(cls, admission_major: AdmissionMajorCode, use_cache: bool = True) -> Dict:
        """
        获取或计算专业身份（带缓存）

        Args:
            admission_major: AdmissionMajorCode 对象
            use_cache: 是否使用缓存

        Returns:
            身份标识字典
        """
        logger.info("开始获取或计算专业身份", extra={
            'admission_major_id': admission_major.id,
            'use_cache': use_cache
        })

        if use_cache:
            cached = cls.get_cached_identity(admission_major.id)
            if cached:
                logger.info("缓存命中，使用缓存身份", extra={'admission_major_id': admission_major.id})
                return cached

        # 计算身份
        identity = cls.get_admission_major_identity(admission_major)
        logger.debug("重新计算专业身份", extra={'admission_major_id': admission_major.id})

        # 写入缓存
        if use_cache:
            cls.set_cached_identity(admission_major.id, identity)
            logger.info("新计算的身份已写入缓存", extra={'admission_major_id': admission_major.id})

        return identity

    @classmethod
    def clear_cache(cls, admission_major_id: Optional[int] = None):
        """
        清除缓存

        Args:
            admission_major_id: 可选，清除特定记录的缓存；不传则清除所有
        """
        if admission_major_id:
            cache_key = f"{cls.CACHE_PREFIX}major:{admission_major_id}"
            deleted_count = cache.delete(cache_key)
            logger.info("清除指定专业身份缓存", extra={
                'admission_major_id': admission_major_id,
                'cache_key': cache_key,
                'deleted_count': deleted_count
            })
        else:
            # 清除所有相关缓存（使用通配符，需要 Redis 支持）
            redis_cache = caches['default']
            logger.warning("正在清除所有专业身份缓存")

            # 注意：delete_pattern 需要 Redis 支持
            try:
                keys = redis_cache.keys(f"{cls.CACHE_PREFIX}*")
                if keys:
                    deleted_count = redis_cache.delete_many(keys)
                    logger.warning("批量清除专业身份缓存完成", extra={
                        'key_pattern': f"{cls.CACHE_PREFIX}*",
                        'deleted_count': deleted_count
                    })
                else:
                    logger.info("无匹配的缓存键需要清除")
            except Exception as e:
                logger.error("清除缓存时发生异常", exc_info=True, extra={
                    'error': str(e)
                })