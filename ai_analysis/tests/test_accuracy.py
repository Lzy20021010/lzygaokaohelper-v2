from collections import defaultdict
from .BaseTestCase import DemandAnalysisTestCase
from ..services.DemandAnalysisDispatcher import DemandAnalysisDispatcher

class AccuracyComparisonTest(DemandAnalysisTestCase):
    def setUp(self):
        self.dispatcher = DemandAnalysisDispatcher()
        self.base_dir = 'E:/软件工程（专科起点）（全日制本科）/2F 学校课程学习/2025-2026-2/毕业设计（论文）/选题实现/付费咨询业务测试用例'
        self.results = {
            'QW': {'correct': 0, 'total': 0},
            'BT': {'correct': 0, 'total': 0},
            'RULE': {'correct': 0, 'total': 0}
        }

    # 按难度等级测试准确率
    def test_accuracy_by_difficulty(self):
        # 定义难度分类
        difficulty_map = {
            'easy': [
                "想报计算机专业，希望在杭州就业",
                "我是医卫类考生，护理专业怎么样",
                "经管类专业有哪些推荐",
            ],
            'medium': [
                "想学医，但也可以考虑计算机，最好在浙江或江苏",
                "我分数不高，想找个好就业的，学费便宜点",
            ],
            'hard': [
                "我弟弟参加了 2022 年福建春考，语数英 + 政治 + 通用 + 信息技术一共 432 分",
                "高中春考 658 分，排名是 2319，然后我是女生不知道要报什么专业",
            ]
        }

        accuracy_stats = {
            'easy': defaultdict(lambda: {'correct': 0, 'total': 0}),
            'medium': defaultdict(lambda: {'correct': 0, 'total': 0}),
            'hard': defaultdict(lambda: {'correct': 0, 'total': 0})
        }

        for difficulty, cases in difficulty_map.items():
            for i, text in enumerate(cases):
                # 为每个案例生成期望结果（简化版）
                expected = self._generate_simple_expected(text)

                for strategy in ['QW', 'BT', 'RULE']:
                    accuracy_stats[difficulty][strategy]['total'] += 1

                    try:
                        if strategy == 'QW':
                            result = self.dispatcher._try_qwen_analysis(
                                self.test_student.id, text, 2025
                            )
                        elif strategy == 'BT':
                            result = self.dispatcher._try_bert_analysis(
                                self.test_student.id, text, 2025
                            )
                        else:
                            result = self.dispatcher._analyze_with_rule(
                                text, self.test_student.id, 2025
                            )

                        # 简单验证
                        if self._is_result_acceptable(result, expected):
                            accuracy_stats[difficulty][strategy]['correct'] += 1

                    except Exception:
                        pass  # 计为错误

        # 打印统计结果
        print("\n=== 按难度等级统计的准确率 ===")
        for difficulty in ['easy', 'medium', 'hard']:
            print(f"\n{difficulty.upper()}难度:")
            for strategy in ['QW', 'BT', 'RULE']:
                stats = accuracy_stats[difficulty][strategy]
                if stats['total'] > 0:
                    rate = stats['correct'] / stats['total'] * 100
                    print(f"  {strategy}: {rate:.1f}% ({stats['correct']}/{stats['total']})")

    # 生成简化的期望结果
    def _generate_simple_expected(self, text: str) -> dict:
        expected = {'major_categories': [], 'keywords': []}

        if '计算机' in text or '软件' in text:
            expected['major_categories'].append('CP')
        if '医' in text or '护理' in text:
            expected['major_categories'].append('YW')
        if '经管' in text or '会计' in text:
            expected['major_categories'].append('JG')

        expected['keywords'] = text.split()
        return expected

    # 判断结果是否可接受
    def _is_result_acceptable(self, result: dict, expected: dict) -> bool:
        if not result or not expected:
            return False

        result_majors = result.get('major_preference', [])
        result_categories = [m.get('cat') for m in result_majors]

        # 至少有一个专业类别匹配
        return any(cat in result_categories for cat in expected['major_categories'])