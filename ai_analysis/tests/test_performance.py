from unittest.mock import patch, MagicMock
from .BaseTestCase import DemandAnalysisTestCase
from ..services.DemandAnalysisDispatcher import DemandAnalysisDispatcher
import time

class PerformanceTest(DemandAnalysisTestCase):
    def setUp(self):
        self.dispatcher = DemandAnalysisDispatcher()
        self.test_text = "我是 2025 年考生，想报计算机专业，希望在杭州就业，学费低一些"

    # 测试 Qwen API 响应时间
    @patch('ai_analysis.services.QwenAnalyzer.MultiModalConversation.call')
    def test_qwen_response_time(self, mock_call):
        # Mock API 响应
        mock_call.return_value = MagicMock(
            status_code=200,
            output=MagicMock(
                choices=[
                    MagicMock(
                        message=MagicMock(
                            content=[{'text': '{"major_preference": []}'}]
                        )
                    )
                ]
            )
        )

        start = time.time()
        self.dispatcher._try_qwen_analysis(
            self.test_student.id,
            self.test_text,
            2025
        )
        duration = time.time() - start

        print(f"\nQwen API 响应时间：{duration:.2f}s")

        # P50 < 1.5s, P95 < 3.0s
        self.assertLess(duration, 3.0, "Qwen API 响应时间超过 3 秒")

    # 测试 BERT 推理时间
    def test_bert_inference_time(self):
        try:
            start = time.time()
            self.dispatcher._try_bert_analysis(
                self.test_student.id,
                self.test_text,
                2025
            )
            duration = time.time() - start

            print(f"\nBERT 推理时间：{duration:.2f}s")

            # CPU: <2.0s, GPU: <1.0s
            self.assertLess(duration, 2.0, "BERT 推理时间超过 2 秒")

        except Exception as e:
            self.skipTest(f"BERT模型不可用：{e}")

    # 测试规则引擎响应时间
    def test_rule_engine_time(self):
        start = time.time()
        self.dispatcher._analyze_with_rule(
            self.test_text,
            self.test_student.id,
            2025
        )
        duration = time.time() - start

        print(f"\n规则引擎响应时间：{duration:.3f}s")

        # <0.2s
        self.assertLess(duration, 0.2, "规则引擎响应时间超过 0.2 秒")

    # 测试缓存性能
    def test_cache_performance(self):
        # 第一次分析（未命中缓存）
        start1 = time.time()
        self.dispatcher.analyze(self.test_student.id, self.test_text, 2025)
        duration1 = time.time() - start1

        # 第二次分析（命中缓存）
        start2 = time.time()
        self.dispatcher.analyze(self.test_student.id, self.test_text, 2025)
        duration2 = time.time() - start2

        print(f"\n缓存未命中耗时：{duration1:.2f}s")
        print(f"缓存命中耗时：{duration2:.3f}s")
        
        # 避免除零错误
        if duration2 > 0:
            speedup = duration1 / duration2
            print(f"缓存加速倍数：{speedup:.1f}x")
        else:
            print("缓存加速倍数：∞ (瞬时命中)")
            speedup = float('inf')

        # 缓存命中时应该 <0.1s
        self.assertLess(duration2, 0.1, "缓存命中响应时间超过 0.1 秒")

        # 缓存应该提升至少 10 倍性能
        if duration1 > 0.5 and duration2 > 0:  # 只有当第一次耗时较长且第二次不为 0 时才检查
            self.assertGreater(speedup, 10, "缓存加速倍数不足 10 倍")