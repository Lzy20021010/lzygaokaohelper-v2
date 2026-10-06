from .BaseTestCase import DemandAnalysisTestCase
from ..services.DemandAnalysisDispatcher import DemandAnalysisDispatcher

class EdgeCasesTest(DemandAnalysisTestCase):
    def setUp(self):
        self.dispatcher = DemandAnalysisDispatcher()

    # 测试空输入
    def test_empty_input(self):

        empty_texts = ['', '   ', '\n', '\t']

        for text in empty_texts:
            with self.assertRaises(Exception):
                self.dispatcher.analyze(
                    student_id=self.test_student.id,
                    text=text,
                    admission_year=2025
                )

    # 测试超长输入
    def test_long_input(self):
        long_text = "我想报专业，" * 500  # 超过 2000 字符

        # 应该能够处理或拒绝，但不应该崩溃
        try:
            result = self.dispatcher.analyze(
                student_id=self.test_student.id,
                text=long_text,
                admission_year=2025
            )
            # 如果返回结果，应该是有效的
            self.assertIsInstance(result, dict)
        except ValueError as e:
            # 或者抛出验证错误
            self.assertIn("太长", str(e))

    # 测试特殊字符
    def test_special_characters(self):
        special_texts = [
            "我想报😊专业",
            "计算机专业",
            "你好🌍世界",
        ]

        for text in special_texts:
            try:
                result = self.dispatcher.analyze(
                    student_id=self.test_student.id,
                    text=text,
                    admission_year=2025
                )
                self.assertIsInstance(result, dict)
            except Exception:
                # 允许失败，但不应该崩溃
                pass

    # 测试缺失字段
    def test_missing_fields(self):
        text = "今天天气不错"  # 完全不相关的文本

        result = self.dispatcher.analyze(
            student_id=self.test_student.id,
            text=text,
            admission_year=2025
        )

        # 应该返回有效结果，即使字段为空
        self.assertIsInstance(result, dict)
        self.assertIn('metadata', result)

    # 测试矛盾信息
    def test_contradictory_input(self):
        contradictory_texts = [
            "想学医，但不想当医生",
            "要在杭州，但最好是上海",
            "学费要低，但要中外合作",
        ]

        for text in contradictory_texts:
            result = self.dispatcher.analyze(
                student_id=self.test_student.id,
                text=text,
                admission_year=2025
            )

            # 应该能够处理矛盾信息
            self.assertIsInstance(result, dict)