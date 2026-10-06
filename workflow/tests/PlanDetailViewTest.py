"""
志愿方案详情 API 测试

测试范围：
1. 方案详情查询（GET）- 基于角色的权限控制
2. 方案更新（PUT/PATCH）- 权限验证和数据完整性
3. 方案删除（DELETE）- 权限验证和清理
4. AI 方案解析功能

使用方法：
    python manage.py test workflow.tests.PlanDetailViewTest
"""
from datetime import date
from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase
from ..models import Plan, Student

User = get_user_model()

class PlanDetailViewTest(APITestCase):
    # 测试前准备
    def setUp(self):
        # 使用现有用户进行测试
        self.consultant = User.objects.get(username='testcs')
        self.analyst = User.objects.get(username='testas')
        self.admin = User.objects.get(username='testia')

        # 创建测试考生数据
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

        # 创建测试方案
        self.ai_plan = Plan.objects.create(
            student=self.student1,
            name='AI 推荐方案',
            type='AI',
            content={
                'optimal_plan': [
                    {'volunteer_index': 1, 'university_name': '北京大学', 'major_name': '计算机', 'gradient_label': '冲刺', 'probability': 0.35}
                ],
                'gradient_distribution': {'rush': {'count': 1}},
                'success_rate': 0.85,
                'total_slots': 1
            },
            is_final=False
        )

        self.final_plan = Plan.objects.create(
            student=self.student1,
            name='最终方案',
            type='SD',
            content={},
            is_final=True
        )

    # 测试后清理
    def tearDown(self):
        Plan.objects.filter(student__in=[self.student1, self.student2]).delete()
        Student.objects.filter(id__in=[self.student1.id, self.student2.id]).delete()
        
        # 清理其他测试中创建的临时学生
        if hasattr(self, 'other_student'):
            Student.objects.filter(id=self.other_student.id).delete()
    
    # 测试咨询师可以查看自己负责学生的方案详情
    def test_consultant_can_view_own_student_plan(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/plans/{self.ai_plan.id}/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['data']['id'], self.ai_plan.id)
        self.assertEqual(response.data['data']['name'], 'AI 推荐方案')

    # 测试咨询师无法查看其他咨询师负责学生的方案详情
    def test_consultant_cannot_view_others_student_plan(self):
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
            wechat='test_other_cs2',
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
        
        # 为该学生创建方案
        other_plan = Plan.objects.create(
            student=self.other_student,
            name='其他学生方案',
            type='CS',
            content={}
        )
        
        try:
            self.client.force_authenticate(user=self.consultant)
            response = self.client.get(f'/workflow/api/plans/{other_plan.id}/')
            
            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        finally:
            other_plan.delete()

    # 测试管理员可以查看任意方案详情
    def test_admin_can_view_any_plan(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(f'/workflow/api/plans/{self.ai_plan.id}/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])

    # 测试数据分析师无法查看方案详情
    def test_analyst_cannot_view_plan(self):
        self.client.force_authenticate(user=self.analyst)
        response = self.client.get(f'/workflow/api/plans/{self.ai_plan.id}/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试查询不存在的方案
    def test_nonexistent_plan(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/plans/999999/')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # 测试咨询师可以更新自己负责学生的方案
    def test_consultant_can_update_own_student_plan(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'name': '更新后的方案名称',
            'type': 'CS',
            'content': {'updated': True},
            'is_final': True
        }

        response = self.client.put(f'/workflow/api/plans/{self.ai_plan.id}/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['message'], '方案更新成功')
        self.assertEqual(response.data['data']['name'], '更新后的方案名称')
        self.assertTrue(response.data['data']['is_final'])

    # 测试咨询师不能更新其他咨询师负责学生的方案
    def test_consultant_cannot_update_others_student_plan(self):
        other_plan = Plan.objects.create(
            student=self.student2,
            name='其他学生方案',
            type='CS',
            content={}
        )

        self.client.force_authenticate(user=self.consultant)
        data = {'name': '尝试更新'}

        response = self.client.put(f'/workflow/api/plans/{other_plan.id}/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试使用 PATCH 方法部分更新方案
    def test_partial_update_with_patch(self):
        self.client.force_authenticate(user=self.consultant)
        data = {'is_final': True}

        response = self.client.patch(f'/workflow/api/plans/{self.ai_plan.id}/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])
        self.assertTrue(response.data['data']['is_final'])

    # 测试咨询师可以删除自己负责学生的方案
    def test_consultant_can_delete_own_student_plan(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.delete(f'/workflow/api/plans/{self.ai_plan.id}/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['message'], f'方案 "AI 推荐方案" 删除成功')

        # 验证方案已被删除
        from ..models import Plan
        self.assertFalse(Plan.objects.filter(id=self.ai_plan.id).exists())

    # 测试咨询师不能删除其他咨询师负责学生的方案
    def test_consultant_cannot_delete_others_student_plan(self):
        other_plan = Plan.objects.create(
            student=self.student2,
            name='其他学生方案',
            type='CS',
            content={}
        )

        self.client.force_authenticate(user=self.consultant)
        response = self.client.delete(f'/workflow/api/plans/{other_plan.id}/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试管理员可以删除任意方案
    def test_admin_can_delete_any_plan(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.delete(f'/workflow/api/plans/{self.ai_plan.id}/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])