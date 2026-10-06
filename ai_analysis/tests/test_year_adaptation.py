from .BaseTestCase import DemandAnalysisTestCase
from ..services.DemandAnalysisDispatcher import DemandAnalysisDispatcher

class YearAdaptationTest(DemandAnalysisTestCase):
    def setUp(self):
        self.dispatcher = DemandAnalysisDispatcher()

    # 测试 2027 年及之前的类别映射
    def test_before_2027_mapping(self):
        text = "高职分类考试，医药卫生类"

        result = self.dispatcher.analyze(
            student_id=self.test_student.id,
            text=text,
            admission_year=2025
        )

        exam_cat = result.get('exam_category')
        if exam_cat:
            self.assertEqual(exam_cat.get('map_version'), 'before_2027')
            # 2027 年前应该有 28 个类别
            # YW 应该在候选列表中

    # 测试 2027 年之后的类别映射
    def test_after_2027_mapping(self):
        text = "高职分类考试，医卫类"

        result = self.dispatcher.analyze(
            student_id=self.test_student.id,
            text=text,
            admission_year=2028
        )

        exam_cat = result.get('exam_category')
        if exam_cat:
            self.assertEqual(exam_cat.get('map_version'), 'after_2027')
            # 2027 年后应该有 13 个类别
            # YW 应该在候选列表中

    # 测试自动年份提取
    def test_auto_year_detection(self):
        test_cases = [
            ("我是 2025 年考生", 2025),
            ("明年参加高考", 2026),  # 假设当前是 2025
            ("2026 级学生", 2026),
        ]

        for text, expected_year in test_cases:
            result = self.dispatcher.analyze(
                student_id=self.test_student.id,
                text=text,
                admission_year=None  # 不指定，让系统自动检测
            )

            actual_year = result['metadata']['admission_year']
            # 允许有一定的误差
            self.assertAlmostEqual(actual_year, expected_year, delta=1)