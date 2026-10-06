from unittest.mock import patch
from .BaseTestCase import DemandAnalysisTestCase
from ..services.DemandAnalysisDispatcher import DemandAnalysisDispatcher

class MixedDispatcherTest(DemandAnalysisTestCase):
    def setUp(self):
        self.dispatcher = DemandAnalysisDispatcher()
        self.base_dir = 'F:/临时文档/付费咨询业务测试用例'

    # 测试降级顺序
    def test_fallback_order(self):
        # 正常情况：Qwen 成功
        with patch.object(self.dispatcher, '_try_qwen_analysis') as mock_qwen:
            mock_qwen.return_value = {'test': 'qwen_result'}

            result = self.dispatcher.analyze(
                student_id=self.test_student.id,
                text="想报计算机专业"
            )

            self.assertEqual(result['test'], 'qwen_result')
            mock_qwen.assert_called_once()

    # v2（M1-2）：降级链路收敛为 Qwen -> Rule，BERT 已摘除
    def test_fallback_order_config(self):
        self.assertEqual(self.dispatcher.fallback_order, ['qwen', 'rule'])

    def test_bert_entries_removed(self):
        self.assertFalse(hasattr(self.dispatcher, '_try_bert_analysis'))
        self.assertFalse(hasattr(self.dispatcher, 'bert_analyzer'))
        self.assertNotIn('bert_calls', self.dispatcher.get_performance_stats())

    # 测试 Qwen 失败时直接降级到规则引擎（原"降级到 BERT"用例改写）
    def test_fallback_to_rule_when_qwen_fails(self):
        with patch.object(self.dispatcher, '_try_qwen_analysis') as mock_qwen:
            mock_qwen.side_effect = Exception("API Error")

            result = self.dispatcher.analyze(
                student_id=self.test_student.id,
                text="想报计算机专业-降级验证用例"
            )

            self.assertIsInstance(result, dict)
            self.assertEqual(result['metadata']['src'], 'RULE')
            mock_qwen.assert_called_once()

    # 测试缓存命中
    def test_cache_hit(self):
        text = "测试缓存命中文本-M1-2"

        # 第一次分析
        result1 = self.dispatcher.analyze(
            student_id=self.test_student.id,
            text=text,
            admission_year=2025
        )

        # 第二次分析（应该命中缓存）
        result2 = self.dispatcher.analyze(
            student_id=self.test_student.id,
            text=text,
            admission_year=2025
        )

        # 两次结果应该相同
        self.assertEqual(result1['metadata']['time'], result2['metadata']['time'])

    # 测试不同年份缓存隔离
    def test_cache_miss_different_year(self):
        text = "测试不同年份-M1-2"

        result1 = self.dispatcher.analyze(
            student_id=self.test_student.id,
            text=text,
            admission_year=2025
        )

        result2 = self.dispatcher.analyze(
            student_id=self.test_student.id,
            text=text,
            admission_year=2026
        )

        # 不同年份应该有不同的分析结果
        self.assertNotEqual(
            result1['metadata']['admission_year'],
            result2['metadata']['admission_year']
        )