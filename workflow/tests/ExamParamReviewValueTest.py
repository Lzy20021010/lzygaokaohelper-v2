# -*- coding: utf-8 -*-
"""UAT-P[3]：审定值必须为数值（可正可负、可小数、可为零），禁止审定为空。"""
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase

from workflow.models import ExamYearParam

User = get_user_model()


class ExamParamReviewValueTest(APITestCase):
    def setUp(self):
        self.ia = User.objects.create_user(username='uatp_ia', password='x', role='IA')
        self.client.force_authenticate(user=self.ia)
        self.row = ExamYearParam.objects.create(
            exam_type='GK', candidate_type='WL', admission_year=2026,
            param_key='pub_regular_rank', status=ExamYearParam.STATUS_AUTO,
            suggested_value=151698, reviewed_value=None)

    def _post(self, value):
        return self.client.post('/workflow/api/exam-params/%d/review/' % self.row.id,
                                {'value': value, 'note': 'UAT-P[3] 校验'},
                                format='json')

    def test_t1_null_rejected(self):
        r = self._post(None)
        self.assertEqual(r.status_code, 400, r.data)

    def test_t2_string_rejected(self):
        r = self._post('abc')
        self.assertEqual(r.status_code, 400, r.data)

    def test_t3_numeric_string_rejected(self):
        r = self._post('151698')
        self.assertEqual(r.status_code, 400, r.data)

    def test_t4_bool_rejected(self):
        r = self._post(True)
        self.assertEqual(r.status_code, 400, r.data)

    def test_t5_zero_accepted(self):
        r = self._post(0)
        self.assertEqual(r.status_code, 200, r.data)
        self.row.refresh_from_db()
        self.assertEqual(self.row.reviewed_value, 0)
        self.assertEqual(self.row.status, ExamYearParam.STATUS_REVIEWED)

    def test_t6_negative_decimal_accepted(self):
        r = self._post(-0.033222)
        self.assertEqual(r.status_code, 200, r.data)
        self.row.refresh_from_db()
        self.assertAlmostEqual(self.row.reviewed_value, -0.033222, places=6)
