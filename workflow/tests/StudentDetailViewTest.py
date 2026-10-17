from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from workflow.models import Student
from datetime import date

User = get_user_model()

class StudentDetailViewTest(APITestCase):
    # 测试前置设置
    def setUp(self):
        # 使用现有用户进行测试
        self.consultant = User.objects.get(username='testcs')
        self.analyst = User.objects.get(username='testas')
        self.admin = User.objects.get(username='testia')

        # 创建测试考生数据
        self.student1 = Student.objects.create(
            name='张三',
            gender='M',
            mobile='13800138001',
            wechat='zhangsan123',
            admission_year=2024,
            exam_type='GK',
            candidate_type='WL',
            optional_subjects='CH,GE',
            score='650',
            rank='1500',
            health_restrictions='无',
            consultant=self.consultant,
            order_date=date.today()
        )

        self.student2 = Student.objects.create(
            name='李四',
            gender='F',
            mobile='13800138002',
            wechat='lisi456',
            admission_year=2024,
            exam_type='VE',
            candidate_type='GS',
            score='450',
            rank='5000',
            health_restrictions='无',
            consultant=self.admin,
            order_date=date.today()
        )

    # 测试咨询师可以查看自己负责的考生详情
    def test_consultant_can_view_own_student(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/students/{self.student1.id}/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['data']['name'], '张三')

    # 测试咨询师无法查看其他咨询师负责的考生
    def test_consultant_cannot_view_others_student(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/students/{self.student2.id}/')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # 测试管理员可以查看任意考生详情
    def test_admin_can_view_any_student(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(f'/workflow/api/students/{self.student1.id}/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['data']['name'], '张三')

    # 测试数据分析师无法查看考生详情
    def test_analyst_cannot_view_student_detail(self):
        self.client.force_authenticate(user=self.analyst)
        response = self.client.get(f'/workflow/api/students/{self.student1.id}/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试咨询师可以更新自己负责的考生信息
    def test_consultant_update_own_student(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'score': '680',
            'rank': '1200'
        }

        response = self.client.patch(f'/workflow/api/students/{self.student1.id}/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # 注意：响应结构可能包含嵌套的data字段
        if 'data' in response.data:
            self.assertEqual(response.data['data']['score'], '680')
        else:
            self.assertEqual(response.data['score'], '680')

    # 测试咨询师不能将考生指派给其他咨询师
    def test_consultant_cannot_assign_to_other_consultant(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'consultant': self.admin.id
        }

        response = self.client.patch(f'/workflow/api/students/{self.student1.id}/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试管理员可以重新指派考生
    def test_admin_can_reassign_student(self):
        self.client.force_authenticate(user=self.admin)
        data = {
            'consultant': self.consultant.id
        }

        response = self.client.patch(f'/workflow/api/students/{self.student2.id}/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['data']['consultant_name'], self.consultant.username)

    # CR-005 扩③：详情三键可空返回 → PATCH 更新后 ORM/缓存/详情再查逐字一致（防假通过B/C）
    def test_detail_and_patch_cr005_fields_roundtrip(self):
        self.client.force_authenticate(user=self.consultant)

        # 历史考生（setUp 未带新字段）→ 详情返回 3 键为 null（非缺键、非空串）
        response = self.client.get(f'/workflow/api/students/{self.student1.id}/')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        for key in ('source_platform', 'exam_province', 'high_school'):
            self.assertIn(key, response.data['data'])
            self.assertIsNone(response.data['data'][key])

        # PATCH 更新三字段
        patch_data = {
            'source_platform': '嗨写志愿',
            'exam_province': '江苏',
            'high_school': '南京外国语学校',
        }
        patched = self.client.patch(
            f'/workflow/api/students/{self.student1.id}/', patch_data, format='json'
        )
        self.assertEqual(patched.status_code, status.HTTP_200_OK)

        # 防假通过B：ORM 直查与入参逐字一致
        self.student1.refresh_from_db()
        self.assertEqual(self.student1.source_platform, '嗨写志愿')
        self.assertEqual(self.student1.exam_province, '江苏')
        self.assertEqual(self.student1.high_school, '南京外国语学校')

        # 防假通过C：缓存字典已随 save 失效重建，为新值
        cached = Student.get_cached(self.student1.id)
        self.assertEqual(cached['source_platform'], '嗨写志愿')
        self.assertEqual(cached['exam_province'], '江苏')
        self.assertEqual(cached['high_school'], '南京外国语学校')

        # 详情再查（视图层 get_cached 路径）与入参逐字一致
        refetch = self.client.get(f'/workflow/api/students/{self.student1.id}/')
        self.assertEqual(refetch.status_code, status.HTTP_200_OK)
        for key, value in patch_data.items():
            self.assertEqual(refetch.data['data'][key], value)
