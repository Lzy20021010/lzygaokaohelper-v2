from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from workflow.models import Student
from datetime import date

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

class StudentDetailViewTest(APITestCase):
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
            'exam_province': 'JS',
            'high_school': '南京外国语学校',
        }
        patched = self.client.patch(
            f'/workflow/api/students/{self.student1.id}/', patch_data, format='json'
        )
        self.assertEqual(patched.status_code, status.HTTP_200_OK)

        # 防假通过B：ORM 直查与入参逐字一致
        self.student1.refresh_from_db()
        self.assertEqual(self.student1.source_platform, '嗨写志愿')
        self.assertEqual(self.student1.exam_province, 'JS')
        self.assertEqual(self.student1.high_school, '南京外国语学校')

        # 防假通过C：缓存字典已随 save 失效重建，为新值
        cached = Student.get_cached(self.student1.id)
        self.assertEqual(cached['source_platform'], '嗨写志愿')
        self.assertEqual(cached['exam_province'], 'JS')
        self.assertEqual(cached['high_school'], '南京外国语学校')

        # 详情再查（视图层 get_cached 路径）与入参逐字一致
        refetch = self.client.get(f'/workflow/api/students/{self.student1.id}/')
        self.assertEqual(refetch.status_code, status.HTTP_200_OK)
        for key, value in patch_data.items():
            self.assertEqual(refetch.data['data'][key], value)


    # ===== P 链路：录取字段与进度派生（BE-W21-22） =====

    def test_admission_fields_patch(self):
        """录取两字段可经 PATCH 写入并在库内落地"""
        self.client.force_authenticate(user=self.consultant)
        url = f'/workflow/api/students/{self.student1.id}/'
        resp = self.client.patch(url, {
            'final_admission_school': '福建船政交通职业学院',
            'final_admission_major_name': '道路与桥梁工程技术',
        }, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.student1.refresh_from_db()
        self.assertEqual(self.student1.final_admission_school, '福建船政交通职业学院')
        self.assertEqual(self.student1.final_admission_major_name, '道路与桥梁工程技术')

    def test_admission_fields_in_cached_detail(self):
        """🔴 防 Q-03 复现：缓存命中的详情响应必须带两个录取键"""
        self.student1.final_admission_school = '漳州职业技术学院'
        self.student1.final_admission_major_name = '电子信息工程技术'
        self.student1.save()  # save() 内部清缓存，本次 GET 会重建缓存

        self.client.force_authenticate(user=self.consultant)
        url = f'/workflow/api/students/{self.student1.id}/'

        first = self.client.get(url)          # 缓存未命中 → 走序列化器并写入缓存
        self.assertEqual(first.status_code, status.HTTP_200_OK)
        data1 = first.data['data']
        self.assertEqual(data1['final_admission_school'], '漳州职业技术学院')
        self.assertEqual(data1['final_admission_major_name'], '电子信息工程技术')

        second = self.client.get(url)         # 缓存命中 → 直接返回手写字典
        self.assertEqual(second.status_code, status.HTTP_200_OK)
        data2 = second.data['data']
        self.assertIn('final_admission_school', data2)
        self.assertIn('final_admission_major_name', data2)
        self.assertEqual(data2['final_admission_school'], '漳州职业技术学院')
        self.assertTrue(second.data.get('from_cache'))

    def test_progress_is_paid_false_when_no_order(self):
        """无订单不得 404，返回 200 且 is_paid=False"""
        self.client.force_authenticate(user=self.consultant)
        url = f'/workflow/api/students/{self.student1.id}/progress/'
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertFalse(resp.data['data']['is_paid'])
        self.assertNotIn('status', resp.data['data'])
        self.assertNotIn('orders', resp.data['data'])

    def test_progress_is_paid_true_when_order_paid(self):
        """存在 payment_status=PD 的订单时 is_paid=True"""
        from decimal import Decimal
        from workflow.models import ServiceOrder
        order = ServiceOrder.objects.create(
            student=self.student1,
            total_amount=Decimal('2400.00'),
        )
        # 直更绕过模型 save() 的派生汇总，确保 PD 落地
        ServiceOrder.objects.filter(pk=order.pk).update(payment_status='PD')

        self.client.force_authenticate(user=self.consultant)
        url = f'/workflow/api/students/{self.student1.id}/progress/'
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(resp.data['data']['is_paid'])

    def test_progress_hides_other_consultant_student(self):
        """CS 访问他人负责的考生 → 404（不得泄漏 is_paid）"""
        self.client.force_authenticate(user=self.consultant)
        url = f'/workflow/api/students/{self.student2.id}/progress/'
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
