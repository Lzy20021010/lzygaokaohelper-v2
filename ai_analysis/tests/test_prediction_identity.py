"""
专业身份映射器单元测试

测试覆盖：
1. 招生类型特征提取
2. 身份哈希计算
3. 跨年度分组
4. 缓存机制
"""
from django.core.cache import cache
from django.test import TestCase
from unittest.mock import Mock
from ai_analysis.services.ProfessionalIdentityMapper import ProfessionalIdentityMapper

class ProfessionalIdentityMapperTest(TestCase):
    # 测试前清空缓存
    def setUp(self):
        cache.clear()

    # 测试空名称提取
    def test_extract_program_type_empty(self):
        result = ProfessionalIdentityMapper._extract_program_type('')
        self.assertEqual(result, '')

        result = ProfessionalIdentityMapper._extract_program_type(None)
        self.assertEqual(result, '')

    def test_extract_program_type_normal(self):
        """测试普通类专业提取"""
        result = ProfessionalIdentityMapper._extract_program_type('福建师范大学')
        self.assertEqual(result, '')

        result = ProfessionalIdentityMapper._extract_program_type('清华大学')
        self.assertEqual(result, '')

    # 测试关键词提取
    def test_extract_program_type_keywords(self):
        test_cases = [
            ('福建卫生职业技术学院 (高本贯通)', '高本贯通'),
            ('厦门大学 (中外合作)', '中外合作'),
            ('福州大学 (闽台合作)', '闽台合作'),
            ('福建师范大学 (定向培养)', '定向培养'),
            ('泉州师范学院 (公费师范)', '公费师范'),
        ]

        for project_name, expected in test_cases:
            with self.subTest(project_name=project_name):
                result = ProfessionalIdentityMapper._extract_program_type(project_name)
                self.assertEqual(result, expected)

    # 测试哈希一致性
    def test_get_identity_hash_consistency(self):
        hash1 = ProfessionalIdentityMapper.get_identity_hash(
            university_id=1,
            major_catalog_id=100,
            candidate_type='WL',
            program_type='高本贯通',
            major_direction=''
        )

        hash2 = ProfessionalIdentityMapper.get_identity_hash(
            university_id=1,
            major_catalog_id=100,
            candidate_type='WL',
            program_type='高本贯通',
            major_direction=''
        )

        self.assertEqual(hash1, hash2)

    # 测试哈希唯一性
    def test_get_identity_hash_uniqueness(self):
        hash1 = ProfessionalIdentityMapper.get_identity_hash(
            university_id=1,
            major_catalog_id=100,
            candidate_type='WL',
            program_type='',
            major_direction=''
        )

        hash2 = ProfessionalIdentityMapper.get_identity_hash(
            university_id=1,
            major_catalog_id=100,
            candidate_type='LS',  # 不同考生类别
            program_type='',
            major_direction=''
        )

        self.assertNotEqual(hash1, hash2)

    # 测试获取招生专业身份
    def test_get_admission_major_identity(self):
        # Mock AdmissionMajorCode 对象
        mock_university = Mock()
        mock_university.id = 1

        mock_admission_code = Mock()
        mock_admission_code.university = mock_university
        mock_admission_code.university_id = 1
        mock_admission_code.project_name = '福建卫生职业技术学院 (高本贯通)'

        mock_major = Mock()
        mock_major.id = 100

        mock_admission_major = Mock()
        mock_admission_major.admission_code = mock_admission_code
        mock_admission_major.major = mock_major
        mock_admission_major.major_id = 100
        mock_admission_major.candidate_type = 'WL'
        mock_admission_major.major_direction = ''

        identity = ProfessionalIdentityMapper.get_admission_major_identity(mock_admission_major)

        self.assertEqual(identity['university_id'], 1)
        self.assertEqual(identity['major_catalog_id'], 100)
        self.assertEqual(identity['candidate_type'], 'WL')
        self.assertEqual(identity['program_type'], '高本贯通')
        self.assertIn('identity_hash', identity)
        self.assertEqual(len(identity['identity_hash']), 64)  # SHA256 长度

    # 测试按身份分组
    def test_group_by_identity(self):
        # Mock 多个 AdmissionMajorCode 对象
        mock_majors = []

        # 创建两个相同身份的专业
        for i in range(2):
            mock_university = Mock()
            mock_university.id = 1

            mock_admission_code = Mock()
            mock_admission_code.university = mock_university
            mock_admission_code.university_id = 1
            mock_admission_code.project_name = '福建师范大学'
            mock_admission_code.admission_year = 2023 + i

            mock_major = Mock()
            mock_major.id = 100

            mock_admission_major = Mock()
            mock_admission_major.id = i + 1
            mock_admission_major.admission_code = mock_admission_code
            mock_admission_major.major = mock_major
            mock_admission_major.major_id = 100
            mock_admission_major.candidate_type = 'WL'
            mock_admission_major.major_direction = ''

            mock_majors.append(mock_admission_major)

        # 创建一个不同身份的专业
        mock_university_diff = Mock()
        mock_university_diff.id = 2

        mock_admission_code_diff = Mock()
        mock_admission_code_diff.university = mock_university_diff
        mock_admission_code_diff.university_id = 2
        mock_admission_code_diff.project_name = '厦门大学 (中外合作)'
        mock_admission_code_diff.admission_year = 2023

        mock_major_diff = Mock()
        mock_major_diff.id = 200

        mock_admission_major_diff = Mock()
        mock_admission_major_diff.id = 3
        mock_admission_major_diff.admission_code = mock_admission_code_diff
        mock_admission_major_diff.major = mock_major_diff
        mock_admission_major_diff.major_id = 200
        mock_admission_major_diff.candidate_type = 'WL'
        mock_admission_major_diff.major_direction = ''

        mock_majors.append(mock_admission_major_diff)

        # 执行分组
        groups = ProfessionalIdentityMapper.group_by_identity(mock_majors)

        # 验证分组结果
        self.assertEqual(len(groups), 2)  # 应该分为 2 组

        # 第一组应该有 2 个专业
        first_group = list(groups.values())[0]
        self.assertEqual(len(first_group['admission_majors']), 2)

        # 第二组应该有 1 个专业
        second_group = list(groups.values())[1]
        self.assertEqual(len(second_group['admission_majors']), 1)

    # 测试缓存机制
    def test_cache_mechanism(self):
        mock_university = Mock()
        mock_university.id = 1

        mock_admission_code = Mock()
        mock_admission_code.university = mock_university
        mock_admission_code.university_id = 1
        mock_admission_code.project_name = '福建师范大学'

        mock_major = Mock()
        mock_major.id = 100

        mock_admission_major = Mock()
        mock_admission_major.id = 999
        mock_admission_major.admission_code = mock_admission_code
        mock_admission_major.major = mock_major
        mock_admission_major.major_id = 100
        mock_admission_major.candidate_type = 'WL'
        mock_admission_major.major_direction = ''

        # 第一次调用（应该写入缓存）
        identity1 = ProfessionalIdentityMapper.get_or_compute_identity(
            mock_admission_major,
            use_cache=True
        )

        # 第二次调用（应该命中缓存）
        identity2 = ProfessionalIdentityMapper.get_or_compute_identity(
            mock_admission_major,
            use_cache=True
        )

        # 验证两次结果相同
        self.assertEqual(identity1['identity_hash'], identity2['identity_hash'])

        # 验证缓存确实存在
        cached_identity = ProfessionalIdentityMapper.get_cached_identity(999)
        self.assertIsNotNone(cached_identity)
        self.assertEqual(cached_identity['identity_hash'], identity1['identity_hash'])

        # 清除缓存
        ProfessionalIdentityMapper.clear_cache(999)
        cached_identity_after_clear = ProfessionalIdentityMapper.get_cached_identity(999)
        self.assertIsNone(cached_identity_after_clear)