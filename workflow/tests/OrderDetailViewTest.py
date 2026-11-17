from datetime import date
from decimal import Decimal
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from ..models import Student, ServiceOrder, Payment, ServiceProduct

User = get_user_model()

def _ensure_user(username, role):
    """取测试账号；测试库由迁移新建、无种子数据，缺则就地创建。"""
    user, created = User.objects.get_or_create(
        username=username, defaults={'role': role}
    )
    if created:
        user.set_unusable_password()
        user.save(update_fields=['password'])
    return user


class OrderDetailViewTest(APITestCase):
    # 测试前置设置
    def setUp(self):
        # 测试库由迁移新建、天然无种子账号 ⇒ 账号在测试内自给，
        # 不依赖「先跑 create_users」这类隐式前置。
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
            order_date=date(2024, 6, 1)
        )

        # 合规产品：年度与考生一致、接单窗口覆盖考生接单时间
        # （夹具直建，不受产品序列化器的「窗口须落在该年度内」规则约束）
        self.product = ServiceProduct.objects.create(
            name='测试产品',
            valid_year=2024,
            order_start_date=date(2024, 1, 1),
            order_end_date=date(2024, 12, 31),
            provinces=['FJ'],
            exam_types=['GK'],
            allow_repeat=True,
        )

        # 创建测试订单数据
        self.order = ServiceOrder.objects.create(
            student=self.student1,
            product=self.product,
            total_amount=1200.00,
            notes='高考志愿填报咨询服务'  # W-1: paid_amount 为只读派生字段，夹具不再直写
        )

    # 测试咨询师无权查看订单详情（订单功能不对 CS 开放，Lzy 2026-11-15 裁定）
    def test_consultant_cannot_view_order(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/orders/{self.order.id}/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试管理员可以查看任意订单详情
    def test_admin_can_view_any_order(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(f'/workflow/api/orders/{self.order.id}/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['data']['total_amount'], '1200.00')

    # 测试数据分析师无法查看订单详情
    def test_analyst_cannot_view_order_detail(self):
        self.client.force_authenticate(user=self.analyst)
        response = self.client.get(f'/workflow/api/orders/{self.order.id}/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试咨询师无权改单（订单功能不对 CS 开放）；被拒后订单须原样不动
    def test_consultant_cannot_update_order(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'notes': '更新后的订单备注',
            'total_amount': 1500.00
        }

        response = self.client.patch(f'/workflow/api/orders/{self.order.id}/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.order.refresh_from_db()
        self.assertEqual(self.order.total_amount, Decimal('1200.00'))

    # 测试订单支付状态自动更新（W-1：由支付记录驱动，payments 汇总为唯一真相来源）
    def test_order_payment_status_update(self):
        self.client.force_authenticate(user=self.admin)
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
        self.client.force_authenticate(user=self.admin)
        data = {
            'total_amount': -500.00,  # 负数金额
        }

        response = self.client.patch(f'/workflow/api/orders/{self.order.id}/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

    # 测试 paid_amount 为只读派生字段：请求携带返回 400（WF-CONTRACT-20261007-src）
    def test_paid_amount_is_read_only(self):
        self.client.force_authenticate(user=self.admin)
        data = {
            'paid_amount': 1200.00
        }

        response = self.client.patch(f'/workflow/api/orders/{self.order.id}/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('paid_amount', response.data['errors'])

        # 显式拒绝后，派生字段未被改写（订单初始无支付记录，应为 0.00）
        self.order.refresh_from_db()
        self.assertEqual(self.order.paid_amount, Decimal('0.00'))

    # ===== 任何一次修改都必须挂产品并按新建标准核验（BE-W21-35）=====
    def _make_product(self, name, valid_year, start, end):
        return ServiceProduct.objects.create(
            name=name,
            valid_year=valid_year,
            order_start_date=start,
            order_end_date=end,
            provinces=['FJ'],
            exam_types=['GK'],
            allow_repeat=True,
        )

    def _make_empty_order(self):
        """无产品的订单：模拟历史数据，用来验证「修改必须补绑」"""
        return ServiceOrder.objects.create(
            student=self.student1,
            total_amount=1000.00,
        )

    def test_patch_notes_without_product_rejected(self):
        """无产品订单只改备注 ⇒ 400，提示选择服务产品"""
        order = self._make_empty_order()
        self.client.force_authenticate(user=self.admin)
        response = self.client.patch(
            f'/workflow/api/orders/{order.id}/',
            {'notes': '只改备注'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('请选择服务产品', str(response.data))

    def test_patch_product_rejected_when_year_mismatch(self):
        """改单换到年度不符的产品 ⇒ 400，文案指向年度"""
        product = self._make_product(
            '年度不符产品', 2025, date(2025, 1, 1), date(2025, 12, 31)
        )
        self.client.force_authenticate(user=self.admin)
        response = self.client.patch(
            f'/workflow/api/orders/{self.order.id}/',
            {'product': product.id},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('2025 年招生', str(response.data))

    def test_patch_product_rejected_when_order_date_out_of_window(self):
        """改单换到接单窗口之外的产品 ⇒ 400，文案指向接单时间"""
        product = self._make_product(
            '窗口不符产品', 2024, date(2000, 1, 1), date(2000, 12, 31)
        )
        self.client.force_authenticate(user=self.admin)
        response = self.client.patch(
            f'/workflow/api/orders/{self.order.id}/',
            {'product': product.id},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('有效接单时间', str(response.data))

    def test_patch_bind_product_then_notes_allowed(self):
        """补绑合规产品 ⇒ 200；绑上之后再改备注 ⇒ 200"""
        order = self._make_empty_order()
        self.client.force_authenticate(user=self.admin)

        bind = self.client.patch(
            f'/workflow/api/orders/{order.id}/',
            {'product': self.product.id},
            format='json',
        )
        self.assertEqual(bind.status_code, status.HTTP_200_OK)

        again = self.client.patch(
            f'/workflow/api/orders/{order.id}/',
            {'notes': '补绑后再改备注'},
            format='json',
        )
        self.assertEqual(again.status_code, status.HTTP_200_OK)

    def test_patch_notes_rejected_when_bound_product_year_mismatch(self):
        """历史订单已绑过期年度产品：连改备注也要 400（按新口径执行，不做兼容）"""
        expired = self._make_product(
            '过期产品', 2025, date(2024, 1, 1), date(2030, 12, 31)
        )
        self.order.product = expired
        self.order.save()

        self.client.force_authenticate(user=self.admin)
        response = self.client.patch(
            f'/workflow/api/orders/{self.order.id}/',
            {'notes': '只改备注'},
            format='json',
        )
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('2025 年招生', str(response.data))
