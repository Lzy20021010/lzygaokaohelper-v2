from datetime import date
from decimal import Decimal
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from ..models import Student, ServiceOrder, Payment

User = get_user_model()

class OrderDetailViewTest(APITestCase):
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

        # 创建测试订单数据
        self.order = ServiceOrder.objects.create(
            student=self.student1,
            service_type='VP',
            total_amount=1200.00,
            notes='高考志愿填报咨询服务'  # W-1: paid_amount 为只读派生字段，夹具不再直写
        )

    # 测试咨询师可以查看自己负责学生的订单详情
    def test_consultant_can_view_own_order(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/orders/{self.order.id}/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['data']['service_type'], 'VP')
        self.assertEqual(response.data['data']['total_amount'], '1200.00')

    # 测试管理员可以查看任意订单详情
    def test_admin_can_view_any_order(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(f'/workflow/api/orders/{self.order.id}/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['data']['service_type'], 'VP')

    # 测试数据分析师无法查看订单详情
    def test_analyst_cannot_view_order_detail(self):
        self.client.force_authenticate(user=self.analyst)
        response = self.client.get(f'/workflow/api/orders/{self.order.id}/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试咨询师可以更新自己负责学生的订单
    def test_consultant_can_update_own_order(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'notes': '更新后的订单备注',
            'total_amount': 1500.00
        }

        response = self.client.patch(f'/workflow/api/orders/{self.order.id}/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['message'], '订单更新成功')
        self.assertEqual(response.data['data']['total_amount'], '1500.00')

    # 测试订单支付状态自动更新（W-1：由支付记录驱动，payments 汇总为唯一真相来源）
    def test_order_payment_status_update(self):
        self.client.force_authenticate(user=self.consultant)
        # 创建支付记录 -> Payment.save() 钩子自动调用 order.update_payment_status()
        Payment.objects.create(order=self.order, amount=1200.00, payment_method='WC')

        response = self.client.get(f'/workflow/api/orders/{self.order.id}/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # 验证派生结果：已付=1200 -> 已付清
        self.assertEqual(response.data['data']['payment_status'], 'PD')
        self.assertEqual(response.data['data']['payment_status_display'], '已付清')
        self.assertEqual(response.data['data']['paid_amount'], '1200.00')

    # 测试订单数据验证
    def test_order_update_validation(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'total_amount': -500.00,  # 负数金额
        }

        response = self.client.patch(f'/workflow/api/orders/{self.order.id}/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # 测试 paid_amount 为只读派生字段：请求携带返回 400（WF-CONTRACT-20261007-src）
    def test_paid_amount_is_read_only(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'paid_amount': 1200.00
        }

        response = self.client.patch(f'/workflow/api/orders/{self.order.id}/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('paid_amount', response.data['errors'])

        # 显式拒绝后，派生字段未被改写（订单初始无支付记录，应为 0.00）
        self.order.refresh_from_db()
        self.assertEqual(self.order.paid_amount, Decimal('0.00'))
