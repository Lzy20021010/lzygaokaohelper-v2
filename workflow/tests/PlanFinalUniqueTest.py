"""
B4：is_final「每考生至多一个终稿」单测（6 例）。

对应 M4-B4 §2.A ④ T1-T6；与 PM 侧探针 testscripts/PlanFinalUniqueProbe.py 的 B1-B9 呼应，
但本文件在测试事务内自造数据，不触碰真实库。

跑法：
    python manage.py test workflow.tests.PlanFinalUniqueTest --keepdb --noinput -v 2
"""
from datetime import date

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from rest_framework.test import APITestCase

from ..models import Plan, Student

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


class PlanFinalUniqueTest(APITestCase):
    """B4：is_final 每考生至多一条。6 例。"""

    def setUp(self):
        self.consultant = _ensure_user('testcs', 'CS')

        self.student_a = self._make_student('B4 考生A', '13900000001', 'b4_wechat_a')
        self.student_b = self._make_student('B4 考生B', '13900000002', 'b4_wechat_b')

        self.a1 = self._make_plan(self.student_a, 'A-初稿')
        self.a2 = self._make_plan(self.student_a, 'A-备选')
        self.b1 = self._make_plan(self.student_b, 'B-初稿')

        self.client.force_authenticate(user=self.consultant)

    # ------------------------------------------------------------------ 造数
    def _make_student(self, name, mobile, wechat):
        return Student.objects.create(
            name=name,
            gender='M',
            mobile=mobile,
            wechat=wechat,
            admission_year=2025,
            exam_type='GK',
            candidate_type='WL',
            optional_subjects='CH,BI',
            score='520',
            rank='45000',
            health_restrictions='无',
            consultant=self.consultant,
            order_date=date.today(),
        )

    @staticmethod
    def _make_plan(student, name):
        return Plan.objects.create(
            student=student,
            name=name,
            type='CS',
            content={'mock': True},
            is_final=False,
        )

    def _true_ids(self, student):
        return set(
            Plan.objects.filter(student_id=student.id, is_final=True)
            .values_list('id', flat=True)
        )

    def _patch_final(self, plan, value):
        return self.client.patch(
            '/workflow/api/plans/%d/' % plan.id, {'is_final': value}, format='json'
        )

    # ------------------------------------------------------------------ T1-T6
    def test_t1_set_final_clears_previous(self):
        """T1 考生 A 已有终稿，把另一条设 true ⇒ 200，集合只留新 id，旧 id 落库 False。"""
        Plan.objects.filter(pk=self.a1.pk).update(is_final=True)
        self.assertEqual(self._true_ids(self.student_a), {self.a1.id})

        resp = self._patch_final(self.a2, True)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._true_ids(self.student_a), {self.a2.id})
        self.assertFalse(Plan.objects.get(pk=self.a1.pk).is_final)

    def test_t2_repeat_set_final_is_idempotent(self):
        """T2 重复对同一条设 true ⇒ 200，集合不变，库内仍 1 条。"""
        self.assertEqual(self._patch_final(self.a2, True).status_code, 200)
        resp = self._patch_final(self.a2, True)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._true_ids(self.student_a), {self.a2.id})
        self.assertEqual(
            Plan.objects.filter(student_id=self.student_a.id, is_final=True).count(), 1
        )

    def test_t3_unset_final(self):
        """T3 设 true 后再设 false ⇒ 200，该考生终稿集合为空。"""
        self.assertEqual(self._patch_final(self.a2, True).status_code, 200)
        resp = self._patch_final(self.a2, False)
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self._true_ids(self.student_a), set())

    def test_t4_different_students_isolated(self):
        """T4 考生 A、B 各设一条终稿 ⇒ 互不影响，各 1 条。"""
        self.assertEqual(self._patch_final(self.a1, True).status_code, 200)
        self.assertEqual(self._patch_final(self.b1, True).status_code, 200)
        self.assertEqual(self._true_ids(self.student_a), {self.a1.id})
        self.assertEqual(self._true_ids(self.student_b), {self.b1.id})

    def test_t5_save_update_fields_does_not_clear(self):
        """T5 save(update_fields=['name']) 不触发互斥 ⇒ 原终稿仍为 true。"""
        Plan.objects.filter(pk=self.a1.pk).update(is_final=True)

        plan = Plan.objects.get(pk=self.a1.pk)
        plan.name = 'A-改名'
        plan.save(update_fields=['name'])

        fresh = Plan.objects.get(pk=self.a1.pk)
        self.assertEqual(fresh.name, 'A-改名')
        self.assertTrue(fresh.is_final)
        self.assertEqual(self._true_ids(self.student_a), {self.a1.id})

    def test_t6_direct_update_blocked_by_unique_index(self):
        """T6 绕过 save 直插第二条 true ⇒ DB 唯一索引抛 IntegrityError。"""
        Plan.objects.filter(pk=self.a1.pk).update(is_final=True)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Plan.objects.filter(pk=self.a2.pk).update(is_final=True)

        # 回滚到保存点后事务仍可用，A 的终稿未被污染
        self.assertEqual(self._true_ids(self.student_a), {self.a1.id})