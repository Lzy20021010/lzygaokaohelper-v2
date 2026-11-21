"""
学生志愿方案列表 API 测试

测试范围：
1. 方案列表查询（GET）- 基于角色的权限控制
2. 方案创建（POST）- 咨询师权限验证
3. 统计信息准确性
4. AI 方案解析功能

使用方法：
    python manage.py test workflow.tests.StudentPlanListViewTest
"""
from datetime import date
from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase
from ..models import Plan, Student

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

class StudentPlanListViewTest(APITestCase):
    # 测试前准备
    def setUp(self):
        # 使用现有用户进行测试
        self.consultant = _ensure_user('testcs', 'CS')
        self.analyst = _ensure_user('testas', 'AS')
        self.admin = _ensure_user('testia', 'IA')

        # 创建测试考生数据（复用已有数据结构）
        self.student1 = Student.objects.create(
            name='测试考生 1',
            gender='M',
            mobile='13800138001',
            wechat='test001',
            admission_year=2025,
            exam_type='GK',
            candidate_type='WL',
            optional_subjects='CH,BI',
            score='520',
            rank='45000',
            health_restrictions='无',
            consultant=self.consultant,
            order_date=date.today()
        )

        self.student2 = Student.objects.create(
            name='测试考生 2',
            gender='F',
            mobile='13800138002',
            wechat='test002',
            admission_year=2025,
            exam_type='VE',
            candidate_type='GS',
            score='450',
            rank=None,
            health_restrictions='无',
            consultant=self.admin,
            order_date=date.today()
        )

        # 创建测试方案数据
        self.ai_plan = Plan.objects.create(
            student=self.student1,
            name='AI 推荐方案 - 平衡型',
            type='AI',
            content={
                'student_id': self.student1.id,
                'optimal_plan': [
                    {'volunteer_index': 1, 'university_name': '北京大学', 'major_name': '计算机', 'gradient_label': '冲刺'},
                    {'volunteer_index': 2, 'university_name': '清华大学', 'major_name': '软件', 'gradient_label': '冲刺'},
                    {'volunteer_index': 3, 'university_name': '复旦大学', 'major_name': '人工智能', 'gradient_label': '稳妥'},
                    {'volunteer_index': 4, 'university_name': '上海交大', 'major_name': '电子', 'gradient_label': '稳妥'},
                    {'volunteer_index': 5, 'university_name': '浙江大学', 'major_name': '自动化', 'gradient_label': '保底'},
                ],
                'gradient_distribution': {
                    'rush': {'count': 2, 'label': '冲刺', 'percentage': 40.0},
                    'stable': {'count': 2, 'label': '稳妥', 'percentage': 40.0},
                    'safe': {'count': 1, 'label': '保底', 'percentage': 20.0},
                },
                'total_slots': 5,
                'generated_at': '2026-03-18T10:00:00Z'
            },
            is_final=False
        )

        self.cs_plan = Plan.objects.create(
            student=self.student1,
            name='咨询师方案 - 初稿',
            type='CS',
            content={'note': '手动创建的方案'},
            is_final=False
        )

    # 测试后清理
    def tearDown(self):
        Plan.objects.filter(student__in=[self.student1, self.student2]).delete()
        Student.objects.filter(id__in=[self.student1.id, self.student2.id]).delete()
        
        # 清理其他测试中创建的临时学生
        if hasattr(self, 'other_student'):
            Student.objects.filter(id=self.other_student.id).delete()
    
    # 测试咨询师可以查看自己负责学生的方案列表
    def test_consultant_can_view_own_student_plans(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/students/{self.student1.id}/plans/')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])
        self.assertEqual(len(response.data['data']), 2)
        self.assertIn('statistics', response.data)
        self.assertEqual(response.data['statistics']['total_count'], 2)
    
    # 测试咨询师无法查看其他咨询师负责学生的方案列表
    def test_consultant_cannot_view_others_student_plans(self):
        # 查找另一个不同的咨询师用户
        other_consultant = User.objects.filter(role='CS').exclude(id=self.consultant.id).first()
        
        # 如果没有其他咨询师，跳过测试
        if not other_consultant:
            self.skipTest("只有一个咨询师用户，无法测试跨咨询师权限")
        
        # 创建属于其他咨询师的学生
        self.other_student = Student.objects.create(
            name='其他咨询师的学生',
            gender='F',
            mobile='13800138003',
            wechat='test_other_cs',
            admission_year=2025,
            exam_type='GK',
            candidate_type='WL',
            optional_subjects='CH,BI',
            score='500',
            rank='50000',
            health_restrictions='无',
            consultant=other_consultant,
            order_date=date.today()
        )
        
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/students/{self.other_student.id}/plans/')
        
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试管理员可以查看任意学生的方案列表
    def test_admin_can_view_any_student_plans(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(f'/workflow/api/students/{self.student1.id}/plans/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])
        self.assertEqual(len(response.data['data']), 2)

    # 测试数据分析师无法查看方案列表
    def test_analyst_cannot_view_plans(self):
        self.client.force_authenticate(user=self.analyst)
        response = self.client.get(f'/workflow/api/students/{self.student1.id}/plans/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试方案列表的统计信息
    def test_plan_list_statistics(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/students/{self.student1.id}/plans/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        stats = response.data['statistics']
        self.assertEqual(stats['total_count'], 2)
        self.assertEqual(stats['consultant_plan_count'], 1)
        self.assertEqual(stats['final_plan_count'], 0)

    # 测试 AI 方案的摘要信息提取
    def test_ai_plan_summary_extraction(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/students/{self.student1.id}/plans/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # 查找 AI 方案
        ai_plan_data = None
        for plan in response.data['data']:
            if plan['type'] == 'AI':
                ai_plan_data = plan
                break

        self.assertIsNotNone(ai_plan_data)
        self.assertIn('optimal_plan_summary', ai_plan_data)
        self.assertEqual(len(ai_plan_data['optimal_plan_summary']), 5)
        self.assertIn('gradient_distribution', ai_plan_data)

    # 测试咨询师可以为自己负责的学生创建方案
    def test_consultant_can_create_plan_for_own_student(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'name': '新方案',
            'type': 'CS',
            'content': {'note': '测试创建'},
            'is_final': False
        }

        response = self.client.post(f'/workflow/api/students/{self.student1.id}/plans/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['message'], '方案创建成功')

    # 测试咨询师不能为其他咨询师的学生创建方案
    def test_consultant_cannot_create_plan_for_others_student(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'name': '新方案',
            'type': 'CS',
            'content': {}
        }

        response = self.client.post(f'/workflow/api/students/{self.student2.id}/plans/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertFalse(response.data['success'])
        self.assertEqual(response.data['message'], '您只能为自己的学生创建方案')

    # 测试管理员可以为任意学生创建方案
    def test_admin_can_create_plan_for_any_student(self):
        self.client.force_authenticate(user=self.admin)
        data = {
            'name': '管理员创建方案',
            'type': 'CS',
            'content': {}
        }

        response = self.client.post(f'/workflow/api/students/{self.student1.id}/plans/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertTrue(response.data['success'])

    # 测试创建方案时缺少必填字段
    def test_create_plan_missing_fields(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'type': 'CS'
            # 缺少 name 和 content
        }

        response = self.client.post(f'/workflow/api/students/{self.student1.id}/plans/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(response.data['success'])