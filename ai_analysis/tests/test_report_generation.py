from common.utils.CacheManager import CacheManager
from datetime import date
from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase
from workflow.models import Plan, Student
from ai_analysis.models import AnalysisRequest
import hashlib

User = get_user_model()

class ReportGenerationViewTest(APITestCase):
    """
    AIGC 志愿方案报告生成视图测试类

    测试场景：
    1. GET 请求 - 获取已有报告（优先读缓存/数据库）
    2. POST 请求 - 强制重新生成报告
    3. 不同报告类型的生成
    4. 权限验证
    5. 参数验证
    """

    @classmethod
    def setUpTestData(cls):
        """
        设置测试数据（所有测试方法共享）

        注意：根据测试数据使用规范，核心业务数据（用户）必须复用现有记录
        """
        # 使用现有用户进行测试
        cls.consultant = User.objects.get(username='testcs')
        cls.analyst = User.objects.get(username='testas')
        cls.admin = User.objects.get(username='testia')

        # 查询现有的学生数据（避免新建）
        existing_student = Student.objects.filter(consultant=cls.consultant).first()
        if not existing_student:
            # 如果确实没有，才创建测试学生
            existing_student = Student.objects.create(
                name='测试考生',
                gender='M',
                mobile='13800138000',
                wechat='test_wechat',
                admission_year=2025,
                exam_type='GK',
                candidate_type='WL',
                optional_subjects='CH,BI',
                score='520',
                rank='45000',
                health_restrictions='无',
                consultant=cls.consultant,
                order_date=date.today()
            )

        cls.student = existing_student

        # 查询现有的 Plan 数据
        existing_plan = Plan.objects.filter(student=cls.student).first()
        if not existing_plan:
            # 如果确实没有，才创建测试方案
            existing_plan = Plan.objects.create(
                student=cls.student,
                name='测试方案',
                type='AI',
                content={
                    'optimal_plan': [
                        {
                            'volunteer_index': 1,
                            'university_name': '北京大学',
                            'major_name': '计算机科学与技术',
                            'admission_code': '10001',
                            'major_code': '080901',
                            'gradient_label': '冲刺',
                            'probability': 0.35
                        }
                    ],
                    'gradient_distribution': {
                        'rush': {'count': 1, 'label': '冲刺', 'percentage': 50.0},
                        'stable': {'count': 1, 'label': '稳妥', 'percentage': 50.0}
                    },
                    'success_rate': 0.85,
                    'total_slots': 1
                },
                is_final=False
            )

        cls.plan = existing_plan

    # 每个测试前的准备工作
    def setUp(self):
        self.client.force_authenticate(user=self.consultant)

    # 清理测试数据
    def tearDown(self):
        # 删除测试生成的 AnalysisRequest 记录
        AnalysisRequest.objects.filter(
            student=self.student,
            request_type='RP'
        ).delete()

    # 辅助方法：检查响应数据结构
    def _assert_report_structure(self, data):
        self.assertIn('title', data)
        self.assertIn('content', data)
        self.assertIn('plan_id', data)
        self.assertIn('plan_name', data)
        self.assertIn('plan_type', data)
        self.assertIn('generated_at', data)
        self.assertIn('report_type', data)

        # 可选字段
        self.assertIn('highlights', data)
        self.assertIn('suggestions', data)

        # 类型验证
        self.assertIsInstance(data['title'], str)
        self.assertIsInstance(data['content'], str)
        self.assertIsInstance(data['plan_id'], int)
        self.assertIsInstance(data['plan_name'], str)
        self.assertIsInstance(data['plan_type'], str)
        self.assertIsInstance(data['highlights'], list)
        self.assertIsInstance(data['suggestions'], list)

    # 测试 GET 请求 - 默认报告类型（IN）
    def test_get_report_default_type(self):
        url = f'/ai_analysis/api/report-generation/{self.plan.id}/'

        # 发送 GET 请求（不传 report_type，使用默认值 IN）
        response = self.client.get(url)

        # 第一次调用会生成新报告
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])

        data = response.data['data']
        self._assert_report_structure(data)
        self.assertEqual(data['report_type'], 'IN')
        self.assertEqual(data['plan_id'], self.plan.id)

    # 测试 GET 请求 - 指定报告类型（IN/OP/CO）
    def test_get_report_specific_type(self):
        for report_type in ['IN', 'OP', 'CO']:
            with self.subTest(report_type=report_type):
                url = f'/ai_analysis/api/report-generation/{self.plan.id}/?report_type={report_type}'

                response = self.client.get(url)

                self.assertEqual(response.status_code, status.HTTP_200_OK)
                self.assertTrue(response.data['success'])

                data = response.data['data']
                self._assert_report_structure(data)
                self.assertEqual(data['report_type'], report_type)

    # 测试缓存机制 - 第二次获取应直接返回缓存
    def test_cache_mechanism(self):
        url = f'/ai_analysis/api/report-generation/{self.plan.id}/?report_type=IN'

        # 第一次请求
        response1 = self.client.get(url)
        self.assertEqual(response1.status_code, status.HTTP_200_OK)
        generated_at1 = response1.data['data']['generated_at']

        # 第二次请求（应该从缓存读取）
        response2 = self.client.get(url)
        self.assertEqual(response2.status_code, status.HTTP_200_OK)
        generated_at2 = response2.data['data']['generated_at']

        # 两次返回的时间应该相同（同一份缓存）
        self.assertEqual(generated_at1, generated_at2)

    # 测试 POST 请求 - 强制重新生成
    def test_post_regenerate_report(self):
        url = f'/ai_analysis/api/report-generation/{self.plan.id}/'

        # 先生成一份报告
        response1 = self.client.get(url)
        self.assertEqual(response1.status_code, status.HTTP_200_OK)
        generated_at1 = response1.data['data']['generated_at']

        # POST 强制重新生成
        response2 = self.client.post(url, {'report_type': 'IN'}, format='json')

        # 应该返回 201 Created
        self.assertEqual(response2.status_code, status.HTTP_201_CREATED)
        self.assertTrue(response2.data['success'])
        self.assertIn('message', response2.data)

        # 新生成的报告时间应该不同
        generated_at2 = response2.data['data']['generated_at']
        self.assertNotEqual(generated_at1, generated_at2)

    # 测试权限 - 未授权用户
    def test_permission_unauthorized(self):
        # 创建一个普通用户
        normal_user = User.objects.create_user(
            username='normal_user',
            password='test123',
            role='ST'  # 学生角色
        )

        self.client.force_authenticate(user=normal_user)
        url = f'/ai_analysis/api/report-generation/{self.plan.id}/'

        response = self.client.get(url)

        # 应该被拒绝
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试参数验证 - 无效的报告类型
    def test_invalid_report_type(self):
        url = f'/ai_analysis/api/report-generation/{self.plan.id}/?report_type=INVALID'

        response = self.client.get(url)

        # 应该返回 400 Bad Request
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(response.data['success'])
        self.assertIn('无效的报告类型', response.data['message'])

    # 测试方案不存在
    def test_plan_not_exist(self):
        url = f'/ai_analysis/api/report-generation/99999/'

        response = self.client.get(url)

        # 应该返回 404 Not Found
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertFalse(response.data['success'])
        self.assertEqual(response.data['message'], '方案不存在')

    # 测试不同用户角色权限
    def test_different_roles_permission(self):
        url = f'/ai_analysis/api/report-generation/{self.plan.id}/'

        # 测试数据分析师 - 应该被拒绝（AS 不允许访问 AI 分析模块）
        self.client.force_authenticate(user=self.analyst)
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        # 测试管理员 - 应该允许
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

    # 测试报告保存到 AnalysisRequest
    def test_save_to_analysis_request(self):
        # 清除缓存（确保真正执行生成和保存逻辑）
        cache_key_string = f"plan:{self.plan.id}:report:IN"
        cache_key_hash = hashlib.md5(cache_key_string.encode('utf-8')).hexdigest()
        full_cache_key = CacheManager.get_key('ai_analysis', 'report', f'gen:{cache_key_hash}')
        CacheManager.delete(full_cache_key)
        
        # 同时删除数据库中已存在的记录（避免影响测试）
        AnalysisRequest.objects.filter(
            student=self.student,
            request_type='RP',
            input_data__plan_id=self.plan.id,
            input_data__report_type='IN'
        ).delete()
        
        url = f'/ai_analysis/api/report-generation/{self.plan.id}/?report_type=IN'

        # 生成报告
        response = self.client.get(url)
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # 检查数据库中是否有对应的记录
        record = AnalysisRequest.objects.filter(
            student=self.student,
            request_type='RP',
            input_data__plan_id=self.plan.id,
            input_data__report_type='IN',
            status='CL'
        ).first()

        self.assertIsNotNone(record, "报告应该保存到 AnalysisRequest")
        self.assertIsNotNone(record.result_data)
        self.assertEqual(record.result_data['plan_id'], self.plan.id)