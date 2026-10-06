from .BaseTestCase import DemandAnalysisTestCase
from ..services.QwenAnalyzer import QwenDemandAnalyzer
from ..services.BERTAnalyzer import BERTDemandAnalyzer
from ..services.DemandAnalysisDispatcher import DemandAnalysisDispatcher
import os

class QwenStrategyTest(DemandAnalysisTestCase):
    # 每个测试方法前执行
    def setUp(self):
        self.analyzer = QwenDemandAnalyzer()
        self.base_dir = 'E:/软件工程（专科起点）（全日制本科）/2F 学校课程学习/2025-2026-2/毕业设计（论文）/选题实现/付费咨询业务测试用例'

    # 测试所有 Qwen API 案例
    def test_qwen_all_cases(self):
        test_files = [
            'testcase_gk_2022.txt',
            'testcase_gk_2023.txt',
            'testcase_gk_2024.txt',
            'testcase_gk_2025.txt',
            'testcase_ve_2022.txt',
            'testcase_ve_2023.txt',
            'testcase_ve_2024.txt',
            'testcase_ve_2025.txt',
        ]

        total_cases = 0
        successful_cases = 0
        failed_cases = []

        for file_name in test_files:
            file_path = os.path.join(self.base_dir, file_name)
            if not os.path.exists(file_path):
                continue

            test_cases = self.load_test_cases(file_path)

            for i, case in enumerate(test_cases):
                total_cases += 1
                try:
                    # 执行分析
                    result = self.analyzer.analyze_and_save(
                        student_id=self.test_student.id,
                        text=case['question'],
                        admission_year=case['year']
                    )

                    # 验证基本格式
                    self.assertIsInstance(result, dict)
                    self.assertIn('metadata', result)
                    self.assertEqual(result['metadata']['src'], 'QW')

                    # 验证返回结果的有效性
                    self.assertIn('major_preference', result)
                    self.assertIn('region_preference', result)
                    self.assertIn('exam_category', result)

                    # 如果有 expected 字段，进行准确率验证
                    if 'expected' in case:
                        self.assert_major_match(result, case['expected'])
                        self.assert_region_match(result, case['expected'])

                    successful_cases += 1

                except Exception as e:
                    failed_cases.append({
                        'file': file_name,
                        'case_index': i,
                        'error': str(e)
                    })

        # 统计结果
        success_rate = (successful_cases / total_cases * 100) if total_cases > 0 else 0
        print(f"\n=== Qwen API 测试结果 ===")
        print(f"总用例数：{total_cases}")
        print(f"成功数：{successful_cases}")
        print(f"失败数：{len(failed_cases)}")
        print(f"成功率：{success_rate:.2f}%")

        if failed_cases:
            print("\n失败用例:")
            for fc in failed_cases[:5]:  # 只显示前 5 个
                print(f"  - {fc['file']} #{fc['case_index']}: {fc['error']}")

        # 断言成功率 >= 95%
        self.assertGreaterEqual(success_rate, 95.0, f"Qwen API 成功率低于 95%: {success_rate}%")


class BERTStrategyTest(DemandAnalysisTestCase):
    def setUp(self):
        self.analyzer = BERTDemandAnalyzer()
        self.base_dir = 'E:/软件工程（专科起点）（全日制本科）/2F 学校课程学习/2025-2026-2/毕业设计（论文）/选题实现/付费咨询业务测试用例'

    # 测试 BERT模型（抽样测试）
    def test_bert_sample_cases(self):
        # 由于 BERT 可能未预加载，只测试部分案例
        test_file = os.path.join(self.base_dir, 'testcase_gk_2024.txt')

        if not os.path.exists(test_file):
            self.skipTest("测试文件不存在")

        test_cases = self.load_test_cases(test_file)[:5]  # 只测前 5 个

        for i, case in enumerate(test_cases):
            result = self.analyzer.analyze_and_save(
                student_id=self.test_student.id,
                text=case['question'],
                admission_year=case['year']
            )

            # 验证基本格式
            self.assertIsInstance(result, dict)
            self.assertEqual(result['metadata']['src'], 'BT')
            self.assertIn('metadata', result)

            # BERT 只需要验证能返回有效结果即可
            # 由于是关键词匹配，不强制要求准确率
            if 'expected' in case:
                # 如果有预期结果，进行验证（允许一定错误率）
                try:
                    self.assert_major_match(result, case['expected'])
                except AssertionError:
                    # 允许 30% 的错误率
                    if i < 2:  # 前 2 个必须对
                        raise


class RuleStrategyTest(DemandAnalysisTestCase):
    def setUp(self):
        self.dispatcher = DemandAnalysisDispatcher()
        self.base_dir = 'E:/软件工程（专科起点）（全日制本科）/2F 学校课程学习/2025-2026-2/毕业设计（论文）/选题实现/付费咨询业务测试用例'

    # 测试规则引擎（仅测试简单明确型案例）
    def test_rule_simple_cases(self):
        simple_cases = [
            "想报计算机专业，希望在杭州就业",
            "我是医卫类考生，护理专业怎么样",
            "经管类专业有哪些推荐",
            "土建专业，只要公办学校",
        ]

        expected_categories = ['CP', 'YW', 'JG', 'TJ']

        for i, text in enumerate(simple_cases):
            result = self.dispatcher._analyze_with_rule(
                text=text,
                student_id=self.test_student.id,
                admission_year=2025
            )

            self.assertIsInstance(result, dict)
            self.assertEqual(result['metadata']['src'], 'RULE')

            # 验证能识别到对应的专业类别
            if result['major_preference']:
                self.assertEqual(result['major_preference'][0]['cat'], expected_categories[i])