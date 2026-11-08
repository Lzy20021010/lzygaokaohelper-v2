# -*- coding: utf-8 -*-
"""UAT-N：二征口径变更（本年度参数、下一年度消费）+ 单参数重算（T1–T6）。

造数一律 `__TMP_UAT-N` 前缀；`tearDown` 精确删除并复查残留回到基线（双保险：TestCase 事务回滚）。
不碰生产库、不调真实 LLM。
"""
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db.models import Max
from django.test import TestCase
from rest_framework.test import APIClient

from ai_analysis.services.ExamParamCalculator import ExamParamCalculator
from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
from core_data.models import (AdmissionCode, AdmissionData, AdmissionMajorCode,
                              MajorCatalog, ScoreRankTable, University)
from workflow.models import ExamYearParam

User = get_user_model()

E, C = 'GK', 'WL'
RECALC_URL = '/workflow/api/exam-params/recalculate/'
WATCHED = (University, AdmissionCode, AdmissionMajorCode, AdmissionData,
           ScoreRankTable, MajorCatalog, ExamYearParam)


class UatNParamBasisTest(TestCase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.sa = User.objects.create_user(username='__TMP_uatn_sa', password='x', role='SA')
        cls.ia = User.objects.create_user(username='__TMP_uatn_ia', password='x', role='IA')
        cls.cs = User.objects.create_user(username='__TMP_uatn_cs', password='x', role='CS')

    def setUp(self):
        ScoreRankConverter.clear_cache()
        self.addCleanup(ScoreRankConverter.clear_cache)
        self.client = APIClient()
        self._seq = 0
        self._mark = {m: (m.objects.aggregate(mx=Max('id'))['mx'] or 0) for m in WATCHED}

    def tearDown(self):
        for m, mark in self._mark.items():
            m.objects.filter(id__gt=mark).delete()
        for m, mark in self._mark.items():
            self.assertEqual(m.objects.filter(id__gt=mark).count(), 0,
                             '%s 残留未清' % m.__name__)
        ScoreRankConverter.clear_cache()

    # ---------- 造数 ----------
    def _seed_rank(self, year, score, cumulative, benke=False):
        ScoreRankTable.objects.create(
            province='福建', exam_type=E, candidate_type=C, admission_year=year,
            score=score, count=None, cumulative=cumulative, source='official',
            remark='__TMP_UAT-N', batch_line='benke' if benke else '')
        ScoreRankConverter.clear_cache()

    def _seed_plan(self, year, planned, edu='JC', lowest=''):
        self._seq += 1
        n = self._seq
        major = MajorCatalog.objects.create(major_code='98%d' % n, major_name='__TMP 专业%d' % n,
                                            major_category='__TMP', sub_category='__TMP')
        uni = University.objects.create(school_code='%05d' % (71000 + n), name='__TMP 院校%d' % n,
                                        school_nature='PU', education_level=edu,
                                        governing_body='福建省', region='福建', city='福州市',
                                        region_type='1', city_type='1')
        code = AdmissionCode.objects.create(admission_year=year, exam_type=E, university=uni,
                                            project_code='%04d' % (3000 + n),
                                            project_name='__TMP 项目%d' % n)
        am = AdmissionMajorCode.objects.create(admission_code=code, candidate_type=C,
                                               major_code='%03d' % n, major=major)
        AdmissionData.objects.create(admission_major=am, planned_enrollment=str(planned),
                                     lowest_score=lowest, highest_score='', average_score='',
                                     admission_rank='', tuition_fee='')

    def _mk_param(self, year, key, status, reviewed=None, suggested=None):
        return ExamYearParam.objects.create(
            exam_type=E, candidate_type=C, admission_year=year, param_key=key,
            status=status, reviewed_value=reviewed, suggested_value=suggested)

    # ---------- T1 二征按下一年度消费 ----------
    def test_t1_second_round_consumed_from_prev_year(self):
        self._seed_rank(2024, 431, 111573, benke=True)
        self._seed_plan(2024, 1000, edu='JC')
        self._mk_param(2023, 'second_round_plan_delta',
                       ExamYearParam.STATUS_REVIEWED, reviewed=3125)

        rep = ExamParamCalculator.derive(E, C, 2024)
        self.assertEqual(rep['params']['pub_regular_rank']['value'], 109448)   # 111573+1000−3125
        self.assertNotEqual(rep['params']['pub_regular_rank']['value'], 112573)  # 按当年(0)扣的值

    # ---------- T2 二征建议值恒 0 ----------
    def test_t2_second_round_suggested_always_zero(self):
        rep = ExamParamCalculator.derive(E, C, 2024)
        self.assertEqual(rep['params']['second_round_plan_delta']['value'], 0)
        self.assertEqual(rep['params']['second_round_plan_delta']['status'], 'manual')

        self._mk_param(2024, 'second_round_plan_delta',
                       ExamYearParam.STATUS_REVIEWED, reviewed=888)
        rep2 = ExamParamCalculator.derive(E, C, 2024)
        self.assertEqual(rep2['params']['second_round_plan_delta']['value'], 0)

    # ---------- T3 计划回退已审定 fj_pu_plan ----------
    def test_t3_plan_falls_back_to_reviewed(self):
        self._seed_rank(2026, 458, 28140, benke=True)      # 无任何 2026 AdmissionData
        self._mk_param(2026, 'fj_pu_plan', ExamYearParam.STATUS_REVIEWED, reviewed=8173)

        rep = ExamParamCalculator.derive(E, C, 2026)
        self.assertEqual(rep['params']['pub_regular_rank']['value'], 36313)   # 28140+8173−0

    # ---------- T4 pub_low 三入参取生效值 ----------
    def test_t4_pub_low_uses_effective_values(self):
        self._mk_param(2025, 'pub_regular_rank', ExamYearParam.STATUS_REVIEWED, reviewed=147072)
        self._mk_param(2024, 'pub_regular_rank', ExamYearParam.STATUS_REVIEWED, reviewed=131996)
        self._mk_param(2024, 'pub_actual_low_rank', ExamYearParam.STATUS_REVIEWED, reviewed=157116)

        rep = ExamParamCalculator.derive(E, C, 2025)     # 2025 无 AdmissionData，建议值必 ≠147072
        self.assertEqual(rep['params']['pub_low_rank']['value'], 172192)
        self.assertEqual(rep['params']['pub_low_rank']['value'], 147072 + (157116 - 131996))

    # ---------- T5 单参数重算只落一键 ----------
    def test_t5_single_param_recalc_only_one_key(self):
        call_command('derive_exam_params', exam_type=E, candidate_type=C, year=2023,
                     stdout=StringIO())
        snap = {r.param_key: (r.suggested_value, r.updated_at)
                for r in ExamYearParam.objects.filter(exam_type=E, candidate_type=C,
                                                      admission_year=2023)}
        self.assertEqual(len(snap), 15)

        call_command('derive_exam_params', exam_type=E, candidate_type=C, year=2023,
                     param_key='pub_actual_low_rank', stdout=StringIO())
        after = {r.param_key: (r.suggested_value, r.updated_at)
                 for r in ExamYearParam.objects.filter(exam_type=E, candidate_type=C,
                                                       admission_year=2023)}
        self.assertEqual(len(after), 15)
        for k, v in snap.items():
            if k == 'pub_actual_low_rank':
                self.assertNotEqual(after[k][1], v[1], '目标键 updated_at 应变化')
            else:
                self.assertEqual(after[k], v, '非目标键 %s 不应被动到' % k)

    # ---------- T6 权限与参数校验 ----------
    def test_t6_permission_and_validation(self):
        body = {'exam_type': E, 'candidate_type': C, 'year': 2023}
        self.client.force_authenticate(user=self.cs)
        self.assertEqual(self.client.post(RECALC_URL, body, format='json').status_code, 403)

        call_command('derive_exam_params', exam_type=E, candidate_type=C, year=2023,
                     stdout=StringIO())                      # 先建行，供后续单参数重算计数

        self.client.force_authenticate(user=self.ia)
        bad = {'exam_type': E, 'candidate_type': C, 'param_key': 'pub_actual_low_rank'}
        self.assertEqual(self.client.post(RECALC_URL, bad, format='json').status_code, 400)

        ok = dict(body, param_key='pub_actual_low_rank')
        r = self.client.post(RECALC_URL, ok, format='json')
        self.assertEqual(r.status_code, 200)
        self.assertGreaterEqual(r.data['updated'], 1)
