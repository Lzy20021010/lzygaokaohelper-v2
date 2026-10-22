from unittest.mock import patch
from common.utils.CacheManager import CacheManager
from .BaseTestCase import DemandAnalysisTestCase
from ..services.DemandAnalysisDispatcher import DemandAnalysisDispatcher

class MixedDispatcherTest(DemandAnalysisTestCase):
    def setUp(self):
        self.dispatcher = DemandAnalysisDispatcher()
        self.base_dir = 'F:/临时文档/付费咨询业务测试用例'
        # DATA-10-OC-1：analyze() 会读/写 ai_analysis:demand 缓存，且该缓存不随
        # 测试事务回滚。上一轮留下的结果会让本次 analyze() 直接命中、跳过
        # _try_qwen_analysis ⇒「策略被调用」类断言必然 Called 0 times。
        # 前清 = 吸收历史残留（首次换上本修法时也立刻绿）；后清 = 不留垃圾。
        self._purge_demand_cache()
        self.addCleanup(self._purge_demand_cache)

    @staticmethod
    def _purge_demand_cache():
        # 走 CacheManager.delete_pattern：内部归一出 'cache:' 前缀，再由 django_redis
        # 自动补 KEY_PREFIX + VERSION ⇒ 测试进程下只命中 *_test_ 命名空间（DATA-10）。
        CacheManager.delete_pattern('ai_analysis:demand:*')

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

        # DATA-10-OC-1：time 相等是弱证据（两次真实调用若同微秒也可能相等）。
        # 用性能计数器做强证据：必须恰好 1 次 miss + 1 次 hit。
        stats = self.dispatcher.get_performance_stats()
        self.assertEqual(stats['cache_misses'], 1)
        self.assertEqual(stats['cache_hits'], 1)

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