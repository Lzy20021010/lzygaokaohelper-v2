from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase

from ..models import Payment, ServiceOrder, Student

User = get_user_model()


class PaymentEditAmountTest(APITestCase):
    """BE-W21-41：编辑收款金额与新增收款同口径（不得使已付超总额）"""

    def setUp(self):
        self.admin = User.objects.create(username='pm_edit_amt_ia', role='IA')
        self.student = Student.objects.create(
            name='编辑金额测试考生',
            gender='M',
            mobile='13900139003',
            wechat='edit_amt_wx',
            admission_year=2024,
            exam_type='GK',
            candidate_type='WL',
            optional_subjects='CH,GE',
            score='600',
            rank='2000',
            health_restrictions='无',
            order_date=date.today(),
        )
        # 未结清：总额 1000，已收 400
        self.order_partial = ServiceOrder.objects.create(
            student=self.student, total_amount=Decimal('1000.00'), paid_amount=Decimal('0.00')
        )
        self.pay_partial = Payment.objects.create(
            order=self.order_partial, amount=Decimal('400.00'), payment_method='WC'
        )
        # 已结清：总额 1000，已收 1000
        self.order_paid = ServiceOrder.objects.create(
            student=self.student, total_amount=Decimal('1000.00'), paid_amount=Decimal('0.00')
        )
        self.pay_paid = Payment.objects.create(
            order=self.order_paid, amount=Decimal('1000.00'), payment_method='WC'
        )
        # 历史超付态：总额 1000，两笔各 600（合计 1200）
        self.order_over = ServiceOrder.objects.create(
            student=self.student, total_amount=Decimal('1000.00'), paid_amount=Decimal('0.00')
        )
        self.pay_over_a = Payment.objects.create(
            order=self.order_over, amount=Decimal('600.00'), payment_method='WC'
        )
        Payment.objects.create(order=self.order_over, amount=Decimal('600.00'), payment_method='BK')

        for o in (self.order_partial, self.order_paid, self.order_over):
            o.refresh_from_db()
        self.client.force_authenticate(user=self.admin)

    def _patch(self, payment, amount):
        return self.client.patch(
            f'/workflow/api/payments/{payment.id}/', {'amount': str(amount)}, format='json'
        )

    # 1. 未结清：改大导致超付 -> 400，且 message 可直接展示、库值不变
    def test_reject_when_edit_makes_overpaid(self):
        response = self._patch(self.pay_partial, '1200.00')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(response.data['success'])
        self.assertIn('超过订单总额', response.data['message'])
        self.pay_partial.refresh_from_db()
        self.assertEqual(self.pay_partial.amount, Decimal('400.00'))

    # 2. 未结清：刚好收到总额 -> 放行
    def test_allow_when_edit_reaches_exact_total(self):
        response = self._patch(self.pay_partial, '1000.00')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.order_partial.refresh_from_db()
        self.assertEqual(self.order_partial.paid_amount, Decimal('1000.00'))
        self.assertEqual(self.order_partial.payment_status, 'PD')

    # 3. 已结清：再改大 -> 400
    def test_reject_increase_on_paid_order(self):
        response = self._patch(self.pay_paid, '1200.00')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.pay_paid.refresh_from_db()
        self.assertEqual(self.pay_paid.amount, Decimal('1000.00'))

    # 4. 已结清：改小 -> 放行，状态从 PD 回落 PL
    def test_allow_decrease_on_paid_order(self):
        response = self._patch(self.pay_paid, '800.00')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.order_paid.refresh_from_db()
        self.assertEqual(self.order_paid.paid_amount, Decimal('800.00'))
        self.assertEqual(self.order_paid.payment_status, 'PL')

    # 5. 收款金额必须 > 0
    def test_reject_non_positive_amount(self):
        for amount in ('0.00', '-100.00'):
            response = self._patch(self.pay_partial, amount)
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertIn('收款金额必须大于0', response.data['message'])
        self.pay_partial.refresh_from_db()
        self.assertEqual(self.pay_partial.amount, Decimal('400.00'))

    # 6. 历史超付态：只允许往下调
    def test_overpaid_state_only_allows_decrease(self):
        up = self._patch(self.pay_over_a, '700.00')
        self.assertEqual(up.status_code, status.HTTP_400_BAD_REQUEST)

        down = self._patch(self.pay_over_a, '500.00')
        self.assertEqual(down.status_code, status.HTTP_200_OK)
        self.order_over.refresh_from_db()
        self.assertEqual(self.order_over.paid_amount, Decimal('1100.00'))

    # 7. 既有行为回归：名下有退款的原笔不得修改
    def test_reject_edit_parent_with_refund(self):
        Payment.objects.create(
            order=self.order_paid,
            amount=Decimal('-200.00'),
            payment_method='WC',
            refund_of=self.pay_paid,
        )
        response = self._patch(self.pay_paid, '900.00')
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('已有退款记录', response.data['message'])
