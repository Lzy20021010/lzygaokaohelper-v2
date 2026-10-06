"""
批量运行所有测试

使用方法:
    python manage.py shell
    >>> from ai_analysis.tests.run_all_tests import run_all_tests
    >>> run_all_tests()
"""
import unittest
from django.test.runner import DiscoverRunner

def run_all_tests():
    runner = DiscoverRunner(verbosity=2)

    # 发现并运行所有测试
    suite = unittest.TestLoader().discover(
        start_dir='ai_analysis/tests',
        pattern='test*.py'
    )

    # 运行测试
    result = runner.run_suite(suite)

    # 打印总结
    print("\n" + "="*60)
    print("测试总结")
    print("="*60)
    print(f"总测试数：{result.testsRun}")
    print(f"成功：{result.testsRun - len(result.failures) - len(result.errors)}")
    print(f"失败：{len(result.failures)}")
    print(f"错误：{len(result.errors)}")
    print(f"跳过：{0}")  # Django runner 不直接提供跳过计数

    if result.failures:
        print("\n失败详情:")
        for test, traceback in result.failures:
            print(f"  - {test}: {traceback[:200]}...")

    if result.errors:
        print("\n错误详情:")
        for test, traceback in result.errors:
            print(f"  - {test}: {traceback[:200]}...")

    return result

if __name__ == '__main__':
    run_all_tests()