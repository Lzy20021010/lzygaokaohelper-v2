from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from workflow.models import Student, ServiceOrder
from datetime import date

User = get_user_model()

class StudentOrderListViewTest(APITestCase):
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

        # 创建测试订单数据
        self.order1 = ServiceOrder.objects.create(
            student=self.student1,
            service_type='VP',
            total_amount=1200.00,
            paid_amount=600.00,
            notes='高考志愿填报咨询服务'
        )

        self.order2 = ServiceOrder.objects.create(
            student=self.student2,
            service_type='GP',
            total_amount=800.00,
            paid_amount=800.00,
            notes='高职分类考试志愿填报服务'
        )

    # 测试咨询师可以查看自己负责学生的订单列表
    def test_consultant_can_see_own_student_orders(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/students/{self.student1.id}/orders/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['data']), 1)
        self.assertEqual(response.data['data'][0]['service_type'], 'VP')

    # 测试咨询师无法查看其他咨询师负责学生的订单
    def test_consultant_cannot_see_others_student_orders(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/students/{self.student2.id}/orders/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['data']), 0)

    # 测试管理员可以查看任意学生的订单列表
    def test_admin_can_see_any_student_orders(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(f'/workflow/api/students/{self.student1.id}/orders/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['data']), 1)

    # 测试数据分析师无法访问订单列表
    def test_analyst_cannot_access_orders(self):
        self.client.force_authenticate(user=self.analyst)
        response = self.client.get(f'/workflow/api/students/{self.student1.id}/orders/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试咨询师可以为自己负责的学生创建订单
    def test_consultant_can_create_order_for_own_student(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'service_type': 'VP',
            'total_amount': 1500.00,
            'notes': '新增高考咨询服务订单'
        }

        response = self.client.post(f'/workflow/api/students/{self.student1.id}/orders/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['message'], '订单创建成功')
        self.assertEqual(response.data['data']['total_amount'], '1500.00')

    # 测试咨询师不能为其他咨询师负责的学生创建订单
    def test_consultant_cannot_create_order_for_others_student(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'service_type': 'GP',
            'total_amount': 1000.00,
            'notes': '测试订单'
        }

        response = self.client.post(f'/workflow/api/students/{self.student2.id}/orders/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data['message'], '您只能为自己的学生创建订单')

    # 测试管理员可以为任意学生创建订单
    def test_admin_can_create_order_for_any_student(self):
        self.client.force_authenticate(user=self.admin)
        data = {
            'service_type': 'VP',
            'total_amount': 2000.00,
            'notes': '管理员创建的订单'
        }

        response = self.client.post(f'/workflow/api/students/{self.student1.id}/orders/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['data']['total_amount'], '2000.00')

    # 测试订单数据验证
    def test_order_validation(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'service_type': 'INVALID',  # 无效的服务类型
            'total_amount': -100.00,    # 负数金额
            'notes': '测试验证'
        }

        response = self.client.post(f'/workflow/api/students/{self.student1.id}/orders/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # W-2: 考试类型 × 服务类型 不一致 → 400（显式报错，不静默放行）
    def test_create_order_rejects_exam_type_mismatch(self):
        self.client.force_authenticate(user=self.admin)
        # student1(GK) 提交 GP → 拒绝
        data = {
            'service_type': 'GP',
            'total_amount': 1000.00,
            'notes': 'W-2 mismatch test GK+GP'
        }

        response = self.client.post(f'/workflow/api/students/{self.student1.id}/orders/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(response.data['success'])
        self.assertIn('service_type', response.data['errors'])

        # student2(VE) 提交 VP → 同样拒绝（以管理员身份绕过 CS 归属限制）
        data2 = {
            'service_type': 'VP',
            'total_amount': 1000.00,
            'notes': 'W-2 mismatch test VE+VP'
        }

        response2 = self.client.post(f'/workflow/api/students/{self.student2.id}/orders/', data2, format='json')

        self.assertEqual(response2.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('service_type', response2.data['errors'])

    # W-2: 考试类型 × 服务类型 匹配 → 201
    def test_create_order_accepts_matching_exam_type(self):
        self.client.force_authenticate(user=self.admin)
        # student1(GK) + VP → 通过
        data = {
            'service_type': 'VP',
            'total_amount': 1500.00,
            'notes': 'W-2 match test GK+VP'
        }

        response = self.client.post(f'/workflow/api/students/{self.student1.id}/orders/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['data']['service_type'], 'VP')

        # student2(VE) + GP → 通过
        data2 = {
            'service_type': 'GP',
            'total_amount': 900.00,
            'notes': 'W-2 match test VE+GP'
        }

        response2 = self.client.post(f'/workflow/api/students/{self.student2.id}/orders/', data2, format='json')

        self.assertEqual(response2.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response2.data['data']['service_type'], 'GP')
