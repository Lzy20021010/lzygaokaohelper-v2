from django.test import TestCase
from workflow.models import Student
from datetime import datetime, date
import re

class DemandAnalysisTestCase(TestCase):
    # 设置测试数据（所有测试方法共享）
    @classmethod
    def setUpTestData(cls):
        # 使用现有测试用户（从 memory 中得知有 testcs 用户）
        from user_role.models import SystemUser
        
        cls.test_user = SystemUser.objects.filter(username='testcs').first()
        if not cls.test_user:
            # 如果测试用户不存在，创建一个
            cls.test_user = SystemUser.objects.create_user(
                username='test_consultant',
                password='test123456',
                role='CS'
            )
        
        # 创建测试学生（使用正确的字段名）
        cls.test_student = Student.objects.create(
            name='测试考生',
            gender='M',
            wechat='test_wechat',
            origin_area='福建',
            admission_year=2025,
            exam_type='GK',
            candidate_type='WL',
            optional_subjects='CH,BI',
            score='450',
            rank='100000',
            health_restrictions='无',
            consultant=cls.test_user,
            order_date=date.today()
        )
    
    def load_test_cases(self, file_path: str) -> list:
        """
        加载测试用例文件
        
        Args:
            file_path: 测试用例文件路径
            
        Returns:
            测试用例列表
        """
        test_cases = []
        current_case = {}
        
        with open(file_path, 'r', encoding='utf-8') as f:
            lines = f.readlines()
            
        i = 0
        while i < len(lines):
            line = lines[i].strip()
            
            if line.startswith('问：'):
                # 新问题开始
                if current_case:
                    test_cases.append(current_case)
                
                current_case = {
                    'question': '',
                    'answer': '',
                    'year': self._extract_year_from_filename(file_path),
                    'exam_type': self._extract_exam_type_from_filename(file_path)
                }
                
                # 收集问题内容
                i += 1
                while i < len(lines) and not lines[i].strip().startswith('答：'):
                    current_case['question'] += lines[i] + '\n'
                    i += 1
            
            elif line.startswith('答：'):
                # 收集答案内容
                i += 1
                while i < len(lines) and lines[i].strip() != '':
                    current_case['answer'] += lines[i] + '\n'
                    i += 1
                
                # 提取关键信息
                current_case['expected'] = self._parse_expected_answer(current_case['answer'])
                test_cases.append(current_case)
                current_case = {}
            
            i += 1
        
        return test_cases

    # 从文件名提取年份
    def _extract_year_from_filename(self, file_path: str) -> int:
        match = re.search(r'_(\d{4})\.txt', file_path)
        return int(match.group(1)) if match else datetime.now().year

    # 从文件名提取考试类型
    def _extract_exam_type_from_filename(self, file_path: str) -> str:
        return 'VE' if '_ve_' in file_path else 'GK'
    
    def _parse_expected_answer(self, answer_text: str) -> dict:
        """
        从咨询师回复中提取标准答案
        
        Args:
            answer_text: 咨询师回复文本
            
        Returns:
            期望的结果字典
        """
        expected = {
            'major_categories': [],
            'regions': [],
            'school_types': [],
            'exam_type': None,
            'exam_category': None,
            'special_reqs': [],
            'answer_text': answer_text  # 保存原文本供后续判断
        }
        
        # 专业类别关键词映射
        major_keywords = {
            'CP': ['计算机', '软件', '大数据', '人工智能', '物联网', '嵌入式'],
            'YW': ['医学', '护理', '药学', '中医', '口腔', '临床', '检验', '影像'],
            'JG': ['会计', '财务', '财经', '审计', '经贸', '管理', '电子商务'],
            'JY': ['师范', '教育', '学前', '幼教'],
            'TJ': ['土木', '建筑', '工程', '造价'],
            'JX': ['机械', '机电', '汽车', '制造'],
            'DG': ['电气', '电力', '自动化', '机器人'],
            'DZ': ['电子', '通信', '电子信息'],
            'MS': ['设计', '美术', '艺术', '古琴'],
            'LY': ['旅游', '酒店', '餐饮'],
            'GD': ['城轨', '轨道', '地铁', '铁路', '铁道'],
            'NL': ['农林', '茶叶', '园艺', '园林'],
            'HG': ['化工', '应用化工'],
            'SP': ['食品'],
            'QC': ['汽车'],
            'TD': ['航运', '航海'],
            'CJ': ['财经', '会计'],
            'WG': ['物流'],
            'GS': ['面向高中生'],
        }
        
        # 地域关键词
        region_keywords = ['福建', '福州', '厦门', '泉州', '江苏', '浙江', '广东', '东北']
        
        # 特殊要求关键词
        special_keywords = {
            'PA': ['包分配', '校招'],
            'HE': ['就业', '工作'],
            'HS': ['薪资', '工资', '待遇'],
            'ST': ['稳定', '国企'],
            'LF': ['学费', '公办'],
            'PG': ['专升本', '升本'],
        }
        
        # 提取专业类别
        for code, keywords in major_keywords.items():
            for keyword in keywords:
                if keyword in answer_text:
                    if code not in expected['major_categories']:
                        expected['major_categories'].append(code)
        
        # 提取地域
        for region in region_keywords:
            if region in answer_text:
                expected['regions'].append(region)
        
        # 提取特殊要求
        for code, keywords in special_keywords.items():
            for keyword in keywords:
                if keyword in answer_text:
                    if code not in expected['special_reqs']:
                        expected['special_reqs'].append(code)
        
        # 提取学校类型
        if '公办' in answer_text:
            expected['school_types'].append('GA')
        if '民办' in answer_text:
            expected['school_types'].append('PR')
        
        return expected

    # 断言专业类别匹配
    def assert_major_match(self, result: dict, expected: dict):
        if not expected['major_categories']:
            return
        
        result_majors = result.get('major_preference', [])
        result_categories = [m.get('cat') for m in result_majors if m.get('cat')]
        
        # 至少有一个匹配
        matched = any(cat in result_categories for cat in expected['major_categories'])
        self.assertTrue(
            matched,
            f"专业类别不匹配 - 期望：{expected['major_categories']}, 实际：{result_categories}"
        )

    # 断言地域匹配
    def assert_region_match(self, result: dict, expected: dict):
        if not expected['regions']:
            return
        
        result_regions = result.get('region_preference', [])
        result_prvs = [r.get('prv') for r in result_regions if r.get('prv')]
        
        # 至少有一个匹配
        matched = any(reg in result_prvs for reg in expected['regions'])
        self.assertTrue(
            matched,
            f"地域不匹配 - 期望：{expected['regions']}, 实际：{result_prvs}"
        )

    # 断言考试类型匹配
    def assert_exam_type_match(self, result: dict, expected: dict):
        exam_cat = result.get('exam_category')
        if not exam_cat:
            return
        
        # 默认情况下，GK 文件应该是 GK，VE 文件应该是 VE
        # 除非答案中明确提到另一种类型
        if '春考' in expected.get('answer_text', '') or '高职分类' in expected.get('answer_text', ''):
            self.assertEqual(exam_cat.get('type'), 'VE')
        elif '高考' in expected.get('answer_text', ''):
            self.assertEqual(exam_cat.get('type'), 'GK')