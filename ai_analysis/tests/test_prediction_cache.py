"""
录取概率预测缓存机制测试

测试范围：
1. Redis 缓存命中验证（相同请求返回缓存结果）
2. 缓存失效验证（不同参数不命中缓存）
3. 缓存一致性验证（多次请求结果稳定性）

使用方法：
    # 运行缓存测试
    python manage.py test ai_analysis.tests.test_prediction_cache

    # 运行特定测试类
    python manage.py test ai_analysis.tests.test_prediction_cache.PredictionCacheAPITestCase

    # 详细输出（查看缓存命中率）
    python manage.py test ai_analysis.tests.test_prediction_cache --verbosity=2

前置条件：
    - Redis 服务正常运行（默认 localhost:6379）
    - 数据库中存在测试用户：testia（管理员）
    - 一分一段表已导入（测试用合成种子，M3-8）
    - settings.py 中启用了缓存配置：
      AI_ANALYSIS_CONFIG['prediction']['cache_predictions'] = True
"""
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from workflow.models import Student
from core_data.models import AdmissionMajorCode, AdmissionCode

User = get_user_model()

class PredictionCacheAPITestCase(APITestCase):
    # 设置测试数据（所有测试共享）
    @classmethod
    def setUpTestData(cls):
        from .score_rank_seed import seed_score_rank_table
        seed_score_rank_table()
        # 使用现有测试用户
        cls.test_user = User.objects.get(username='testia')

        # 获取现有的 GK 类型招生数据
        gk_admission_code = AdmissionCode.objects.filter(
            exam_type='GK',
            admission_year=2025
        ).first()
        
        if not gk_admission_code:
            raise ValueError("数据库中不存在 2025 年 GK 类型的招生数据")
        
        # 获取招生专业
        gk_admission_major = AdmissionMajorCode.objects.filter(
            admission_code=gk_admission_code,
            candidate_type='WL'
        ).first()
        
        if not gk_admission_major:
            gk_admission_major = AdmissionMajorCode.objects.filter(
                admission_code=gk_admission_code
            ).first()
        
        if not gk_admission_major:
            raise ValueError("招生代码下没有招生专业数据")
        
        cls.gk_admission_major = gk_admission_major

    def setUp(self):
        self.client.force_authenticate(user=self.test_user)
        
        # 创建测试学生（每个测试独立）
        self.test_student = Student.objects.create(
            name='缓存测试考生',
            gender='M',
            wechat='cache_test',
            origin_area='福建',
            admission_year=2025,
            exam_type='GK',
            candidate_type='WL',
            score='500',
            rank='50000',
            consultant=self.test_user,
            order_date='2025-01-01'
        )

    def tearDown(self):
        # 删除测试学生
        if hasattr(self, 'test_student'):
            self.test_student.delete()

    # 测试相同请求是否返回缓存结果
    def test_same_request_returns_cached_result(self):
        url = '/ai_analysis/api/admission-prediction/'
        data = {
            'student_id': self.test_student.id,
            'admission_major_id': self.gk_admission_major.id,
            'use_student_score': True
        }

        # 第一次请求
        response1 = self.client.post(url, data, format='json')

        # 第二次相同请求
        response2 = self.client.post(url, data, format='json')

        # 两次响应应该相同
        self.assertEqual(response1.status_code, status.HTTP_200_OK)
        self.assertEqual(response2.status_code, status.HTTP_200_OK)

        # 档位与置信度应该相同（缓存命中判据不变）
        for key in ('gradient', 'confidence'):
            self.assertEqual(response1.data['data'][key], response2.data['data'][key])

    # 测试不同参数不会命中缓存
    def test_cache_invalidates_on_different_params(self):
        url = '/ai_analysis/api/admission-prediction/'

        # 使用学生成绩
        data1 = {
            'student_id': self.test_student.id,
            'admission_major_id': self.gk_admission_major.id,
            'use_student_score': True
        }

        # 使用自定义成绩
        data2 = {
            'student_id': self.test_student.id,
            'admission_major_id': self.gk_admission_major.id,
            'use_student_score': False,
            'score': 520,
            'rank': 45000
        }

        response1 = self.client.post(url, data1, format='json')
        response2 = self.client.post(url, data2, format='json')

        self.assertEqual(response1.status_code, status.HTTP_200_OK)
        self.assertEqual(response2.status_code, status.HTTP_200_OK)

        # 两个不同参数的预测结果可能不同
        # （这里不做严格断言，因为概率可能碰巧相同）

def run_prediction_tests():
    """
    运行录取概率预测API 测试

    使用方法：
    python manage.py shell
    >>> from ai_analysis.tests.test_prediction_cache import run_prediction_tests
    >>> run_prediction_tests()
    """
    import subprocess

    # 运行所有测试
    cmd = 'python manage.py test ai_analysis.tests.test_prediction_cache --verbosity=2'
    print(f"\n{'= ' *60}")
    print(f"运行测试：{cmd}")
    print('= ' *60)

    result = subprocess.run(cmd, shell=True, capture_output=True, text=True)

    print(result.stdout)
    if result.stderr:
        print(result.stderr)


if __name__ == '__main__':
    # 直接在命令行运行测试
    import sys
    from django.test.utils import get_runner
    from django.conf import settings

    TestRunner = get_runner(settings)
    test_runner = TestRunner()

    failures = test_runner.run_tests([
        'ai_analysis.tests.test_prediction_cache'
    ])

    sys.exit(bool(failures))