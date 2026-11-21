"""
志愿方案导出视图 - AIGC 接入测试

测试范围：
1. PDF 导出集成 AIGC 报告内容
2. Word 导出集成 AIGC 报告内容
3. GET 接口获取 AIGC 报告
4. AIGC 失败时的降级处理
5. 报告类型参数兼容性（report_type/type）

注意事项：
- 使用现有用户进行测试
- 可 mock AIGC 服务以避免真实 API 调用
- 测试降级逻辑的可靠性

使用方法：
    python manage.py test workflow.tests.PlanExportViewAIGCTest
"""
from datetime import date
from django.contrib.auth import get_user_model
from django.http import HttpRequest
from rest_framework import status
from rest_framework.test import APITestCase
from unittest.mock import patch
from workflow.models import Plan, Student
from workflow.views.PlanExportView import PlanExportView, AIGCReportGenerator
from ai_analysis.models import AnalysisRequest

User = get_user_model()

def _ensure_user(username, role):
    """测试库由迁移新建、无种子账号；缺则就地创建，随用例事务回滚。"""
    user, created = User.objects.get_or_create(
        username=username, defaults={'role': role}
    )
    if created:
        user.set_unusable_password()
        user.save(update_fields=['password'])
    return user

class PlanExportViewAIGCTest(APITestCase):
    """
    PlanExportView AIGC 接入测试类

    测试场景：
    1. _get_report_content() 方法调用 AIGC 服务
    2. AIGC 失败时降级为模板文本
    3. GET 接口获取 AIGC 报告
    4. 报告类型参数兼容性
    """
    @classmethod
    def setUpTestData(cls):
        """
        设置测试数据

        注意：复用现有用户和计划数据
        """
        # 使用现有用户
        cls.consultant = _ensure_user('testcs', 'CS')

        # 查询或创建测试学生
        existing_student = Student.objects.filter(consultant=cls.consultant).first()
        if not existing_student:
            existing_student = Student.objects.create(
                name='测试考生 AIGC',
                gender='M',
                mobile='13800138001',
                wechat='test_aigc',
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

        # 查询或创建测试方案
        existing_plan = Plan.objects.filter(student=cls.student).first()
        if not existing_plan:
            existing_plan = Plan.objects.create(
                student=cls.student,
                name='AIGC 测试方案',
                type='AI',
                content={
                    'optimal_plan': [
                        {
                            'volunteer_index': 1,
                            'university_name': '清华大学',
                            'major_name': '计算机科学',
                            'admission_code': '10002',
                            'major_code': '080901',
                            'gradient_label': '冲刺',
                        }
                    ],
                    'gradient_distribution': {
                        'rush': {'count': 1, 'label': '冲刺', 'percentage': 100.0}
                    },
                    'total_slots': 1
                },
                is_final=False
            )

        cls.plan = existing_plan

    # 每个测试前的准备
    def setUp(self):
        self.client.force_authenticate(user=self.consultant)

    # 清理测试数据
    def tearDown(self):
        AnalysisRequest.objects.filter(
            student=self.student,
            request_type='RP'
        ).delete()

    # 测试 GET 接口 - 成功获取 AIGC 报告
    @patch.object(AIGCReportGenerator, 'generate_report')
    def test_get_report_success(self, mock_generate_report):
        # Mock AIGC 生成器
        mock_generate_report.return_value = {
            'title': '测试报告',
            'content': '这是 AI 生成的报告内容',
            'highlights': ['亮点 1', '亮点 2'],
            'suggestions': [],
            'plan_id': self.plan.id,
            'plan_name': self.plan.name,
            'plan_type': 'AI',
            'generated_at': '2025-03-19T10:00:00',
            'report_type': 'IN'
        }

        url = f'/workflow/api/plans/{self.plan.id}/report/'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['data']['content'], '这是 AI 生成的报告内容')

        # 验证 AIGC 服务被调用
        mock_generate_report.assert_called_once_with(self.plan, 'IN')

    # 测试 GET 接口 - AIGC 失败降级
    @patch.object(AIGCReportGenerator, 'generate_report')
    def test_get_report_fallback(self, mock_generate_report):
        # Mock AIGC 抛出异常
        mock_generate_report.side_effect = Exception("API 调用失败")

        url = f'/workflow/api/plans/{self.plan.id}/report/'
        response = self.client.get(url)

        # 应该返回 500 错误（因为 view 的 get 方法没有 try-catch）
        # 但_export_pdf/_export_word 中的_get_report_content 会降级
        self.assertEqual(response.status_code, status.HTTP_500_INTERNAL_SERVER_ERROR)

    # 测试 _get_report_content 降级逻辑
    @patch.object(AIGCReportGenerator, 'generate_report')
    def test_get_report_content_fallback(self, mock_generate_report):
        # Mock AIGC 抛出异常
        mock_generate_report.side_effect = Exception("网络错误")

        # 创建视图实例
        view = PlanExportView()
        result = view._get_report_content(self.plan)

        # 应该返回模板文本
        self.assertEqual(result['title'], '志愿方案解读报告')
        self.assertIn('方案概况', result['content'])
        self.assertEqual(result['highlights'], [])
        self.assertEqual(result['suggestions'], [])

    # 测试 GET 接口 - 报告类型参数兼容性
    @patch.object(AIGCReportGenerator, 'generate_report')
    def test_report_type_parameter_compatibility(self, mock_generate_report):
        mock_generate_report.return_value = {
            'title': '测试报告',
            'content': '报告内容',
            'highlights': [],
            'suggestions': [],
            'plan_id': self.plan.id,
            'plan_name': self.plan.name,
            'plan_type': 'AI',
            'generated_at': '2025-03-19T10:00:00',
            'report_type': 'OP'
        }

        # 测试旧的 type 参数名
        url = f'/workflow/api/plans/{self.plan.id}/report/?type=OP'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # 验证使用了正确的报告类型
        mock_generate_report.assert_called_with(self.plan, 'OP')

    # 测试 GET 接口 - 小写转大写
    @patch.object(AIGCReportGenerator, 'generate_report')
    def test_report_type_uppercase_conversion(self, mock_generate_report):
        mock_generate_report.return_value = {
            'title': '测试报告',
            'content': '报告内容',
            'highlights': [],
            'suggestions': [],
            'plan_id': self.plan.id,
            'plan_name': self.plan.name,
            'plan_type': 'AI',
            'generated_at': '2025-03-19T10:00:00',
            'report_type': 'IN'
        }

        # 测试小写参数
        url = f'/workflow/api/plans/{self.plan.id}/report/?report_type=in'
        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # 验证转换为大写
        mock_generate_report.assert_called_with(self.plan, 'IN')


    # 测试 PDF 导出集成 AIGC
    @patch.object(AIGCReportGenerator, 'generate_report')
    def test_pdf_export_with_aigc(self, mock_generate_report):
        # Mock AIGC 返回报告
        mock_generate_report.return_value = {
            'title': 'AIGC 报告',
            'content': '这是 AI 生成的个性化报告',
            'highlights': ['特色 1'],
            'suggestions': [],
            'plan_id': self.plan.id,
            'plan_name': self.plan.name,
            'plan_type': 'AI',
            'generated_at': '2025-03-19T10:00:00',
            'report_type': 'IN'
        }

        # 强制从数据库重新加载（确保关联对象已加载）
        fresh_plan = Plan.objects.select_related('student', 'student__consultant').get(pk=self.plan.pk)

        # 创建模拟请求（参考 PlanExportViewTest）
        request = HttpRequest()
        request.method = 'POST'
        request.GET = {'export_format': 'pdf'}
        request.query_params = request.GET
        request.user = self.consultant

        # 直接调用视图
        view = PlanExportView()
        response = view.post(request, pk=fresh_plan.pk)

        # 如果 reportlab 未安装，跳过测试
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("reportlab 库未安装")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('application/pdf', response['Content-Type'])

        # 验证 AIGC 被调用
        mock_generate_report.assert_called_once()

    # 测试 Word 导出集成 AIGC
    @patch.object(AIGCReportGenerator, 'generate_report')
    def test_word_export_with_aigc(self, mock_generate_report):
        # Mock AIGC 返回报告
        mock_generate_report.return_value = {
            'title': 'AIGC 报告',
            'content': '这是 AI 生成的个性化报告',
            'highlights': ['特色 1'],
            'suggestions': [],
            'plan_id': self.plan.id,
            'plan_name': self.plan.name,
            'plan_type': 'AI',
            'generated_at': '2025-03-19T10:00:00',
            'report_type': 'IN'
        }

        # 强制从数据库重新加载（确保关联对象已加载）
        fresh_plan = Plan.objects.select_related('student', 'student__consultant').get(pk=self.plan.pk)

        # 创建模拟请求（参考 PlanExportViewTest）
        request = HttpRequest()
        request.method = 'POST'
        request.GET = {'export_format': 'word'}
        request.query_params = request.GET
        request.user = self.consultant

        # 直接调用视图
        view = PlanExportView()
        response = view.post(request, pk=fresh_plan.pk)

        # 如果 python-docx 未安装，跳过测试
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("python-docx 库未安装")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('application/vnd.openxmlformats-officedocument.wordprocessingml.document', response['Content-Type'])

        # 验证 AIGC 被调用
        mock_generate_report.assert_called_once()

    # 测试权限验证
    def test_permission_check(self):
        other_user = _ensure_user('testas', 'AS')

        self.client.force_authenticate(user=other_user)

        url = f'/workflow/api/plans/{self.plan.id}/report/'
        response = self.client.get(url)

        # 应该被拒绝（不是自己的学生）
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试方案不存在
    def test_plan_not_exist(self):
        url = f'/workflow/api/plans/99999/report/'

        response = self.client.get(url)

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertFalse(response.data['success'])
        self.assertEqual(response.data['message'], '方案不存在')