from django.core.management.base import BaseCommand
from common.utils.CacheManager import CacheManager
from ai_analysis.services.DemandAnalysisDispatcher import DemandAnalysisDispatcher

class Command(BaseCommand):
    help = '显示缓存统计信息'

    def handle(self, *args, **kwargs):
        self.stdout.write(self.style.SUCCESS('=' * 60))
        self.stdout.write(self.style.SUCCESS('缓存统计报告'))
        self.stdout.write(self.style.SUCCESS('=' * 60))

        # 创建临时调度器获取统计
        dispatcher = DemandAnalysisDispatcher()
        stats = dispatcher.get_performance_stats()

        self.stdout.write(f"\n总请求数：{stats['total_requests']}")
        self.stdout.write(f"缓存命中数：{stats['cache_hits']}")
        self.stdout.write(f"缓存未命中数：{stats['cache_misses']}")
        self.stdout.write(f"缓存命中率：{stats['cache_hit_rate']*100:.2f}%")
        self.stdout.write(f"\n平均响应时间：{stats['avg_duration']:.3f}s")
        self.stdout.write(f"总耗时：{stats['total_duration']:.2f}s")

        self.stdout.write(f"\n各策略调用次数:")
        self.stdout.write(f"  - Qwen API: {stats['qwen_calls']}")
        self.stdout.write(f"  - BERT模型：{stats['bert_calls']}")
        self.stdout.write(f"  - 规则引擎：{stats['rule_calls']}")

        # Redis 缓存统计
        redis_stats = CacheManager.get_redis_stats()
        if redis_stats:
            self.stdout.write(f"\nRedis 缓存状态:")
            self.stdout.write(f"  - 已用内存：{redis_stats.get('used_memory_human', 'N/A')}")
            self.stdout.write(f"  - 键数量：{redis_stats.get('db0', {}).get('keys', 0)}")

        self.stdout.write(self.style.SUCCESS('\n' + '=' * 60))