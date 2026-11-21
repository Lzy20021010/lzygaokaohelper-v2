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


class PaymentRefundTest(APITestCase):
    """T75 / BE-W21-39：退款支付记录（对应原笔）与新增收款超付拦截"""

    def setUp(self):
        self.admin = _ensure_user('testia', 'IA')

        self.student = Student.objects.create(
            name='退款测试考生',
            gender='M',
            mobile='13900139001',
            wechat='refund_test_wx',
            admission_year=2024,
            exam_type='GK',
            candidate_type='WL',
            optional_subjects='CH,GE',
            score='600',
            rank='2000',
            health_restrictions='无',
            consultant=self.admin,
            order_date=date.today()
        )

        # 已付清订单：总额 1000，一笔收款 1000
        self.order = ServiceOrder.objects.create(
            student=self.student,
            total_amount=Decimal('1000.00'),
            paid_amount=Decimal('0.00'),
            notes='T75 退款用例订单'
        )
        self.payment = Payment.objects.create(
            order=self.order,
            amount=Decimal('1000.00'),
            payment_method='WC',
            transaction_id='TXN_REFUND_001',
            notes='T75 原笔'
        )
        self.order.refresh_from_db()
        self.client.force_authenticate(user=self.admin)

    def _refund_url(self):
        return f'/workflow/api/orders/{self.order.id}/payments/'

    # 1. 已付清订单可以登记退款，已付相应减少
    def test_can_refund_fully_paid_order(self):
        self.assertEqual(self.order.payment_status, 'PD')

        response = self.client.post(self._refund_url(), {
            'amount': '-300.00',
            'refund_of': self.payment.id,
            'notes': 'T75 部分退款',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['data']['refund_of'], self.payment.id)

        self.order.refresh_from_db()
        self.assertEqual(self.order.paid_amount, Decimal('700.00'))

    # 2. 退款金额超过原笔可退余额 -> 400
    def test_refund_exceeding_parent_amount(self):
        response = self.client.post(self._refund_url(), {
            'amount': '-1200.00',
            'refund_of': self.payment.id,
            'notes': 'T75 超额退款',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('最多还能退', str(response.data))

    # 3. 带 refund_of 但金额为正 -> 400
    def test_refund_amount_must_be_negative(self):
        response = self.client.post(self._refund_url(), {
            'amount': '200.00',
            'refund_of': self.payment.id,
            'notes': 'T75 正数退款',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('必须为负数', str(response.data))

    # 4. 负数但未带 refund_of -> 400（不得凭空记负数收款）
    def test_negative_amount_without_refund_of(self):
        # 用未付清订单：确保走到序列化器校验，而不是被 PD 卡点先拦
        order = ServiceOrder.objects.create(
            student=self.student,
            total_amount=Decimal('1000.00'),
            paid_amount=Decimal('0.00'),
            notes='T75 负数无原笔用例订单'
        )

        response = self.client.post(f'/workflow/api/orders/{order.id}/payments/', {
            'amount': '-100.00',
            'payment_method': 'WC',
            'notes': 'T75 无原笔负数',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('支付金额必须大于0', str(response.data))

    # 5. 退款时前端乱传 payment_method -> 后端沿用原笔
    def test_refund_uses_parent_payment_method(self):
        response = self.client.post(self._refund_url(), {
            'amount': '-100.00',
            'refund_of': self.payment.id,
            'payment_method': 'AL',
            'notes': 'T75 篡改支付方式',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['data']['payment_method'], 'WC')

    # 6. 名下有退款的原笔不得 PATCH
    def test_parent_with_refund_cannot_be_updated(self):
        Payment.objects.create(
            order=self.order,
            amount=Decimal('-100.00'),
            payment_method='WC',
            refund_of=self.payment,
            notes='T75 已存在退款'
        )

        response = self.client.patch(f'/workflow/api/payments/{self.payment.id}/', {
            'notes': 'T75 试图修改原笔',
        }, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('已有退款记录', response.data['message'])

    # 7. 名下有退款的原笔不得删除（16:18 裁定；旧「级联删除」口径作废）
    def test_delete_parent_with_refund_rejected(self):
        refund = Payment.objects.create(
            order=self.order,
            amount=Decimal('-100.00'),
            payment_method='WC',
            refund_of=self.payment,
            notes='有退款的原笔'
        )

        response = self.client.delete(f'/workflow/api/payments/{self.payment.id}/')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(response.data['success'])
        self.assertIn('不能删除', response.data['message'])
        # 原笔与退款都必须还在
        self.assertTrue(Payment.objects.filter(pk=self.payment.id).exists())
        self.assertTrue(Payment.objects.filter(pk=refund.id).exists())

    # 7b. 删除退款记录本身仍允许，删除后原笔解锁
    def test_delete_refund_row_allowed_and_unlocks_parent(self):
        refund = Payment.objects.create(
            order=self.order,
            amount=Decimal('-100.00'),
            payment_method='WC',
            refund_of=self.payment,
            notes='待删除的退款'
        )

        response = self.client.delete(f'/workflow/api/payments/{refund.id}/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertFalse(Payment.objects.filter(pk=refund.id).exists())
        self.assertTrue(Payment.objects.filter(pk=self.payment.id).exists())

        # 原笔名下已无退款 ⇒ 重新可编辑
        patch = self.client.patch(
            f'/workflow/api/payments/{self.payment.id}/',
            {'notes': '退款删除后允许修改'},
            format='json',
        )
        self.assertEqual(patch.status_code, status.HTTP_200_OK)

    # 8. 新增收款超付 -> 400；恰好等于总额 -> 201
    def test_new_payment_overpay_rejected_exact_allowed(self):
        order = ServiceOrder.objects.create(
            student=self.student,
            total_amount=Decimal('1200.00'),
            paid_amount=Decimal('0.00'),
            notes='T75 超付用例订单'
        )
        Payment.objects.create(order=order, amount=Decimal('400.00'), payment_method='BK')
        Payment.objects.create(order=order, amount=Decimal('200.00'), payment_method='BK')
        order.refresh_from_db()

        url = f'/workflow/api/orders/{order.id}/payments/'

        over = self.client.post(url, {
            'amount': '700.00',
            'payment_method': 'AL',
            'notes': 'T75 超付',
        }, format='json')
        self.assertEqual(over.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('超过订单总额', str(over.data))

        exact = self.client.post(url, {
            'amount': '600.00',
            'payment_method': 'AL',
            'notes': 'T75 恰好付清',
        }, format='json')
        self.assertEqual(exact.status_code, status.HTTP_201_CREATED)

        order.refresh_from_db()
        self.assertEqual(order.paid_amount, Decimal('1200.00'))
        self.assertEqual(order.payment_status, 'PD')

class OrderDetailPaymentStructureTest(APITestCase):
    """订单详情的嵌套 payments 必须带退款标识（前端订单详情页的唯一数据来源）"""

    def setUp(self):
        # 自给数据：Student.consultant 可为空（SET_NULL），因此不依赖任何种子账号
        self.student = Student.objects.create(
            name='详情结构测试考生',
            gender='M',
            mobile='13900139002',
            wechat='detail_struct_wx',
            admission_year=2024,
            exam_type='GK',
            candidate_type='WL',
            optional_subjects='CH,GE',
            score='600',
            rank='2000',
            health_restrictions='无',
            order_date=date.today(),
        )
        self.order = ServiceOrder.objects.create(
            student=self.student,
            total_amount=Decimal('1000.00'),
            paid_amount=Decimal('0.00'),
        )
        self.payment = Payment.objects.create(
            order=self.order,
            amount=Decimal('1000.00'),
            payment_method='WC',
        )

    def test_order_detail_payments_have_refund_fields(self):
        data = ServiceOrder.get_cached(self.order.id)
        self.assertTrue(data['payments'])
        row = data['payments'][0]
        self.assertIn('refund_of', row)
        self.assertIn('refund_count', row)
        self.assertIsNone(row['refund_of'])
        self.assertEqual(row['refund_count'], 0)

    def test_refund_row_flag_visible_in_order_detail(self):
        refund = Payment.objects.create(
            order=self.order,
            amount=Decimal('-300.00'),
            payment_method='WC',
            refund_of=self.payment,
        )
        # 本类中尚未读过 get_cached，缓存为空，第一次读即重建，无需手工清缓存
        data = ServiceOrder.get_cached(self.order.id)
        rows = {r['id']: r for r in data['payments']}
        self.assertEqual(rows[self.payment.id]['refund_count'], 1)
        self.assertEqual(rows[refund.id]['refund_of'], self.payment.id)
