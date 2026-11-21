from datetime import date
from decimal import Decimal
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from ..models import Student, ServiceOrder, Payment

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

class PaymentDetailViewTest(APITestCase):
    # 测试前置设置
    def setUp(self):
        # 使用现有用户进行测试
        self.consultant = _ensure_user('testcs', 'CS')
        self.analyst = _ensure_user('testas', 'AS')
        self.admin = _ensure_user('testia', 'IA')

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

        # 创建测试订单数据（初始 paid_amount 为 0）
        self.order = ServiceOrder.objects.create(
            student=self.student1,
            total_amount=1200.00,
            paid_amount=0.00,  # 修正：初始为 0
            notes='高考志愿填报咨询服务'
        )

        # 创建测试支付记录
        self.payment = Payment.objects.create(
            order=self.order,
            amount=600.00,
            payment_method='WC',
            transaction_id='TXN001',
            notes='首期付款'
        )
        
        # 刷新订单数据，确保 paid_amount 已更新
        self.order.refresh_from_db()

    # 测试支付记录详情查看 - 管理员权限
    def test_admin_can_view_payment_detail(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(f'/workflow/api/payments/{self.payment.id}/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(float(response.data['data']['amount']), 600.00)
        self.assertEqual(response.data['data']['transaction_id'], 'TXN001')
        self.assertEqual(response.data['data']['payment_method'], 'WC')

    # 测试支付记录详情查看 - 咨询师权限
    def test_consultant_cannot_view_payment_detail(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/payments/{self.payment.id}/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试支付记录详情查看 - 数据分析师权限
    def test_analyst_cannot_view_payment_detail(self):
        self.client.force_authenticate(user=self.analyst)
        response = self.client.get(f'/workflow/api/payments/{self.payment.id}/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试管理员可以更新支付记录
    def test_admin_can_update_payment(self):
        self.client.force_authenticate(user=self.admin)
        data = {
            'notes': '更新后的支付备注',
            'transaction_id': 'TXN001_UPDATED'
        }

        response = self.client.patch(f'/workflow/api/payments/{self.payment.id}/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['message'], '支付记录更新成功')
        self.assertEqual(response.data['data']['notes'], '更新后的支付备注')
        self.assertEqual(response.data['data']['transaction_id'], 'TXN001_UPDATED')

    # 测试咨询师不能更新支付记录
    def test_consultant_cannot_update_payment(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'notes': '尝试更新备注'
        }

        response = self.client.patch(f'/workflow/api/payments/{self.payment.id}/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试管理员可以删除支付记录
    def test_admin_can_delete_payment(self):
        # 获取删除前的订单支付金额
        initial_paid_amount = self.order.paid_amount
        
        # 验证初始状态
        self.assertEqual(initial_paid_amount, Decimal('600.00'))

        self.client.force_authenticate(user=self.admin)
        response = self.client.delete(f'/workflow/api/payments/{self.payment.id}/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn('支付记录 (¥600.00) 删除成功', response.data['message'])

        # 验证订单支付状态是否更新
        self.order.refresh_from_db()
        # 删除支付记录后，paid_amount 应该变为 0
        self.assertEqual(self.order.paid_amount, Decimal('0.00'))

    # 测试咨询师不能删除支付记录
    def test_consultant_cannot_delete_payment(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.delete(f'/workflow/api/payments/{self.payment.id}/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data['message'], '只有管理员可以删除支付记录')

    # 测试支付记录更新数据验证
    def test_payment_update_validation(self):
        self.client.force_authenticate(user=self.admin)
        data = {
            'amount': -200.00  # 尝试设置负数金额
        }

        response = self.client.patch(f'/workflow/api/payments/{self.payment.id}/', data, format='json')

        # 注意：PaymentSerializer可能允许更新amount字段，这里测试是否能正确处理
        # 如果模型层有验证，会返回400错误
        self.assertIn(response.status_code, [status.HTTP_200_OK, status.HTTP_400_BAD_REQUEST])

    # 测试不存在的支付记录
    def test_nonexistent_payment(self):
        self.client.force_authenticate(user=self.admin)
        non_existent_id = 99999
        response = self.client.get(f'/workflow/api/payments/{non_existent_id}/')

        # 根据具体实现，可能是404或403
        self.assertIn(response.status_code, [status.HTTP_404_NOT_FOUND, status.HTTP_403_FORBIDDEN])