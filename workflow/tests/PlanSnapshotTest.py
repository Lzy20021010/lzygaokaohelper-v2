"""
A7-IMPL：PlanSnapshot 快照/回滚/复制 单测（5 例）。

跑法：
    python manage.py test workflow.tests.PlanSnapshotTest --keepdb --noinput -v 2
"""
from datetime import date

from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from ..models import Plan, PlanSnapshot, Student

User = get_user_model()


class PlanSnapshotTest(APITestCase):
    def setUp(self):
        self.consultant = User.objects.get(username='testcs')

        self.student = Student.objects.create(
            name='SNAP 考生', gender='M', mobile='13900000123',
            wechat='snap_wechat_a', admission_year=2025, exam_type='GK',
            candidate_type='WL', optional_subjects='CH,BI', score='520',
            rank='45000', health_restrictions='无', consultant=self.consultant,
            order_date=date.today(),
        )

        self.client.force_authenticate(user=self.consultant)

    def _make_plan(self, name, ptype='CS', content=None):
        return Plan.objects.create(
            student=self.student, name=name, type=ptype,
            content=content if content is not None else {'v': 1, 'optimal_plan': [{'x': 1}]},
        )

    def _patch(self, plan, payload):
        return self.client.patch('/workflow/api/plans/%d/' % plan.id, payload, format='json')

    def test_t1_update_creates_edit_snapshot(self):
        """T1 CS 方案改 content ⇒ 自动压 edit 快照，旧内容入档。"""
        plan = self._make_plan('T1')
        old = plan.content

        resp = self._patch(plan, {'content': {'v': 2}})
        self.assertEqual(resp.status_code, 200)

        self.assertEqual(plan.snapshots.count(), 1)
        snap = plan.snapshots.first()
        self.assertEqual(snap.reason, 'edit')
        self.assertEqual(snap.content, old)

    def test_t2_final_toggle_no_snapshot(self):
        """T2 仅改 is_final 不压快照。"""
        plan = self._make_plan('T2')

        resp = self._patch(plan, {'is_final': True})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(plan.snapshots.count(), 0)

    def test_t3_ai_content_readonly(self):
        """T3 AI 方案改 content ⇒ 400、零快照、原 content 不变。"""
        plan = self._make_plan('T3', ptype='AI')

        resp = self._patch(plan, {'content': {'v': 9}})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(plan.snapshots.count(), 0)
        plan.refresh_from_db()
        self.assertEqual(plan.content['v'], 1)

    def test_t4_rollback_archives_current_then_restores(self):
        """T4 回滚 ⇒ 当前内容先压 rollback 快照，content 写回所选快照。"""
        plan = self._make_plan('T4')
        old = plan.content
        self._patch(plan, {'content': {'v': 2}})
        snap = plan.snapshots.first()

        resp = self.client.post('/workflow/api/plans/%d/rollback/' % plan.id,
                                {'snapshot_id': snap.id}, format='json')
        self.assertEqual(resp.status_code, 200)

        plan.refresh_from_db()
        self.assertEqual(plan.content, old)
        reasons = set(plan.snapshots.values_list('reason', flat=True))
        self.assertEqual(reasons, {'edit', 'rollback'})

    def test_t5_copy_ai_to_cs(self):
        """T5 AI 复制为 CS ⇒ 新行 type=CS 同 content，原行不动。"""
        plan = self._make_plan('T5', ptype='AI', content={'v': 3})

        resp = self.client.post('/workflow/api/plans/%d/copy/' % plan.id)
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(
            Plan.objects.filter(student=self.student, type='CS',
                                name__contains='CS副本').count(), 1)

        plan.refresh_from_db()
        self.assertEqual(plan.type, 'AI')
        self.assertEqual(plan.content, {'v': 3})
