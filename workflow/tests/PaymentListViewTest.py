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

class PaymentListViewTest(APITestCase):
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

        # 为管理员创建测试考生数据
        self.admin_student = Student.objects.create(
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
        self.order = ServiceOrder.objects.create(
            student=self.student1,
            total_amount=Decimal('1200.00'),
            paid_amount=Decimal('600.00'),
            notes='高考志愿填报咨询服务'
        )

        # 为管理员考生创建订单
        self.admin_order = ServiceOrder.objects.create(
            student=self.admin_student,
            total_amount=Decimal('800.00'),
            paid_amount=Decimal('400.00'),
            notes='高职分类考试咨询服务'
        )

        # 创建测试支付记录
        self.payment1 = Payment.objects.create(
            order=self.order,
            amount=Decimal('400.00'),
            payment_method='WC',
            transaction_id='TXN001',
            notes='首期付款'
        )

        self.payment2 = Payment.objects.create(
            order=self.order,
            amount=Decimal('200.00'),
            payment_method='AL',
            transaction_id='TXN002',
            notes='二期付款'
        )

        # 为管理员订单创建支付记录
        self.admin_payment = Payment.objects.create(
            order=self.admin_order,
            amount=Decimal('400.00'),
            payment_method='BK',
            transaction_id='TXN003',
            notes='管理员订单付款'
        )

    # 测试管理员可以查看订单的支付记录列表
    def test_admin_can_see_order_payments(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(f'/workflow/api/orders/{self.order.id}/payments/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['data']), 2)
        # 验证返回的支付记录
        amounts = [Decimal(payment['amount']) for payment in response.data['data']]
        self.assertIn(Decimal('400.00'), amounts)
        self.assertIn(Decimal('200.00'), amounts)

    # 测试咨询师可以查看自己负责考生相关的支付记录
    def test_consultant_can_see_own_student_payments(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/orders/{self.order.id}/payments/')
        
        # 咨询师应该能看到自己负责考生的支付记录
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['data']), 2)

    # 测试咨询师无法查看管理员负责考生相关的支付记录
    def test_consultant_cannot_see_admin_student_payments(self):
        # 咨询师尝试查看管理员考生的支付记录
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/orders/{self.admin_order.id}/payments/')
        
        # 应该返回空列表（因为无权限访问）
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['data']), 0)

    # 测试数据分析师无法查看支付记录
    def test_analyst_cannot_see_payments(self):
        self.client.force_authenticate(user=self.analyst)
        response = self.client.get(f'/workflow/api/orders/{self.order.id}/payments/')
        
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试管理员可以添加支付记录
    def test_admin_can_add_payment(self):
        self.client.force_authenticate(user=self.admin)
        data = {
            'amount': '600.00',
            'payment_method': 'BK',
            'transaction_id': 'TXN004',
            'notes': '尾款支付'
        }
        
        response = self.client.post(f'/workflow/api/orders/{self.order.id}/payments/', data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['message'], '支付记录添加成功')
        self.assertEqual(Decimal(response.data['data']['amount']), Decimal('600.00'))
        self.assertEqual(response.data['data']['payment_method'], 'BK')
        # 验证order_id不为null
        self.assertIsNotNone(response.data['data']['order_id'])

    # 测试咨询师不能添加支付记录
    def test_consultant_cannot_add_payment(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'amount': '300.00',
            'payment_method': 'WC',
            'notes': '测试支付'
        }
        
        response = self.client.post(f'/workflow/api/orders/{self.order.id}/payments/', data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data['message'], '只有管理员可以添加支付记录')

    # 测试支付记录数据验证 - 金额验证
    def test_payment_amount_validation(self):
        self.client.force_authenticate(user=self.admin)
        data = {
            'amount': '-100.00',  # 负数金额
            'payment_method': 'WC',
            'notes': '测试验证'
        }
        
        response = self.client.post(f'/workflow/api/orders/{self.order.id}/payments/', data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('支付金额必须大于0', str(response.data))

    # 测试支付记录数据验证 - 必填字段验证
    def test_payment_required_fields_validation(self):
        self.client.force_authenticate(user=self.admin)
        data = {
            'amount': '500.00'
            # 缺少payment_method字段
        }
        
        response = self.client.post(f'/workflow/api/orders/{self.order.id}/payments/', data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # 测试不存在的订单
    def test_nonexistent_order(self):
        self.client.force_authenticate(user=self.admin)
        nonexistent_order_id = 99999
        response = self.client.get(f'/workflow/api/orders/{nonexistent_order_id}/payments/')
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['count'], 0)
        self.assertEqual(len(response.data['data']), 0)

    # W-3: 已付清（PD）订单新增支付 -> 400 且不落库
    def test_cannot_add_payment_when_order_fully_paid(self):
        Payment.objects.create(order=self.order, amount=Decimal('600.00'), payment_method='WC')
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, 'PD')

        self.client.force_authenticate(user=self.admin)
        data = {
            'amount': '100.00',
            'payment_method': 'AL',
            'notes': 'W-3 已付清拦截测试'
        }

        response = self.client.post(f'/workflow/api/orders/{self.order.id}/payments/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('已付清', response.data['message'])
        # 被拒不写库：400+200+600 三笔，未新增
        self.assertEqual(Payment.objects.filter(order=self.order).count(), 3)

    # W-3: 部分支付（PL）订单仍可新增支付（回归护栏）
    def test_can_add_payment_when_order_partially_paid(self):
        self.order.refresh_from_db()
        self.assertEqual(self.order.payment_status, 'PL')

        self.client.force_authenticate(user=self.admin)
        data = {
            'amount': '100.00',
            'payment_method': 'AL',
            'notes': 'W-3 PL 回归护栏'
        }

        response = self.client.post(f'/workflow/api/orders/{self.order.id}/payments/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
