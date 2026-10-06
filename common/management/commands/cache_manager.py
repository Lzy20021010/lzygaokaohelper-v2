from django.core.management.base import BaseCommand
from django.core.cache import cache
from common.utils.CacheManager import CacheManager

class Command(BaseCommand):
    help = '缓存管理命令：清理、统计、测试'

    def add_arguments(self, parser):
        parser.add_argument(
            '--action',
            type=str,
            choices=['clear', 'stats', 'test', 'info'],
            default='stats',
            help='操作类型：clear(清理), stats(统计), test(测试), info(详细信息)'
        )
        parser.add_argument(
            '--module',
            type=str,
            choices=['core_data', 'workflow', 'ai_analysis', 'user_role', 'all'],
            default='all',
            help='目标模块'
        )
        parser.add_argument(
            '--pattern',
            type=str,
            help='可选：指定缓存键模式，如 "cd:university:*"'
        )

    def handle(self, *args, **options):
        action = options['action']
        module = options['module']
        pattern = options.get('pattern')

        if action == 'clear':
            self.clear_cache(module, pattern)
        elif action == 'stats':
            self.show_stats()
        elif action == 'test':
            self.test_cache()
        elif action == 'info':
            self.show_detailed_info()

    # 清理缓存
    def clear_cache(self, module: str, pattern: str = None):
        if pattern:
            # 按指定模式清理
            CacheManager.delete_pattern(pattern)
            self.stdout.write(self.style.SUCCESS(
                f'✓ 已清理匹配 "{pattern}" 的缓存'
            ))
        elif module == 'all':
            # 清理所有模块
            for mod in ['core_data', 'workflow', 'ai_analysis', 'user_role']:
                CacheManager.clear_module(mod)
                self.stdout.write(self.style.SUCCESS(f'✓ 已清理 {mod} 模块缓存'))
        else:
            # 清理指定模块
            CacheManager.clear_module(module)
            self.stdout.write(self.style.SUCCESS(f'✓ 已清理 {module} 模块缓存'))

    # 显示统计
    def show_stats(self):
        stats = CacheManager.get_stats()

        self.stdout.write('\n=== Redis 缓存统计 ===')
        self.stdout.write(f"命中数：{stats.get('keyspace_hits', 0)}")
        self.stdout.write(f"未命中数：{stats.get('keyspace_misses', 0)}")
        self.stdout.write(f"命中率：{stats.get('hit_rate', 0)}%")

    # 测试缓存
    def test_cache(self):
        test_key = "tmp:test_key"
        test_value = {"test": "data", "number": 123}

        # 写入测试
        CacheManager.set(test_key, test_value, timeout=60)
        retrieved = CacheManager.get(test_key)

        if retrieved == test_value:
            self.stdout.write(self.style.SUCCESS('✓ 缓存读写测试通过'))
        else:
            self.stdout.write(self.style.ERROR('✗ 缓存读写测试失败'))
            return

        # 删除测试
        CacheManager.delete(test_key)
        if not CacheManager.exists(test_key):
            self.stdout.write(self.style.SUCCESS('✓ 缓存删除测试通过'))
        else:
            self.stdout.write(self.style.ERROR('✗ 缓存删除测试失败'))

    # 显示详细缓存信息
    def show_detailed_info(self):
        try:
            client = cache.client.get_client()

            # 获取 Redis 服务器信息
            info = client.info()

            self.stdout.write('\n=== Redis 服务器信息 ===')
            self.stdout.write(f"Redis 版本：{info.get('redis_version', 'N/A')}")
            self.stdout.write(f"运行模式：{info.get('mode', 'N/A')}")
            self.stdout.write(f"连接客户端数：{info.get('connected_clients', 'N/A')}")
            self.stdout.write(f"已用内存：{info.get('used_memory_human', 'N/A')}")
            self.stdout.write(f"峰值内存：{info.get('used_memory_peak_human', 'N/A')}")

            # 显示各数据库键数量
            self.stdout.write('\n=== 数据库键数量 ===')
            db_size = client.dbsize()
            self.stdout.write(f"当前数据库键总数：{db_size}")

            # 显示各模块缓存键数量
            self.stdout.write('\n=== 各模块缓存分布 ===')
            prefixes = {
                'core_data': 'cd:',
                'workflow': 'wf:',
                'ai_analysis': 'ai:',
                'user_role': 'ur:',
            }

            for module, prefix in prefixes.items():
                keys = client.keys(f"{prefix}*")
                self.stdout.write(f"{module}: {len(keys)} 个缓存键")

        except Exception as e:
            self.stdout.write(self.style.ERROR(f'获取信息失败：{e}'))