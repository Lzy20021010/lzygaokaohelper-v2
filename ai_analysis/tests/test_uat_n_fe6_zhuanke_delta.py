# -*- coding: utf-8 -*-
"""UAT-N-FE6：专科项改用「专科批招生计划增量」生效值（T1–T4）。

T1 源齐 + 2026 jc_plan_delta 审定 −976 ⇒ k_plan_zhuanke = round(−976/T,6)，且 ≠ round(1419/T,6)
T2 源齐但不造审定行              ⇒ k_plan_zhuanke = round(1419/T,6)（默认路径零变化）
T3 源缺 + 审定增量 −976         ⇒ computed / round(−976/T,6) / diag.notes 不含 no_plan
T4 走真实审定接口审 2026 jc_plan_delta ⇒ 2026 k_plan_zhuanke 建议值被联动刷新（验 _LINK_DEPS）

造数 `_TMP_` 前缀 + TestCase 事务回滚；不写生产库、不调 LLM。
"""
from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from ai_analysis.services.ExamParamCalculator import ExamParamCalculator
from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
from core_data.models import (AdmissionCode, AdmissionData, AdmissionMajorCode,
                              MajorCatalog, ScoreRankTable, University)
from workflow.models import ExamYearParam

User = get_user_model()

E, C = 'GK', 'WL'
YEAR, REF = 2026, 2025
T_2025 = 192096.0
PLAN_2025, PLAN_2026 = 59360, 60779
DELTA_REVIEWED = -976
EXP_REVIEWED = round(DELTA_REVIEWED / T_2025, 6)     # -0.005081
EXP_RAW = round((PLAN_2026 - PLAN_2025) / T_2025, 6)  # 0.007387


class UatNFe6ZhuankeDeltaTest(TestCase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.user = User.objects.create_user(username='_TMP_fe6_sa', password='x', role='SA')
        cls.major = MajorCatalog.objects.create(
            major_code='980004', major_name='_TMP FE6 专业',
            major_category='_TMP', sub_category='_TMP')

    def setUp(self):
        ScoreRankConverter.clear_cache()
        self.addCleanup(ScoreRankConverter.clear_cache)
        self._seq = 0

    # ---------- 造数 ----------
    def _seed_rank(self, year, score, cumulative, benke=False):
        ScoreRankTable.objects.create(
            province='福建', exam_type=E, candidate_type=C, admission_year=year,
            score=score, count=None, cumulative=cumulative, source='official',
            remark='_TMP_FE6', batch_line='benke' if benke else '')
        ScoreRankConverter.clear_cache()

    def _seed_plan(self, year, total):
        self._seq += 1
        n = self._seq
        uni = University.objects.create(school_code='%05d' % (72000 + n), name='_TMP FE6 院校%d' % n,
                                        school_nature='PU', education_level='JC',
                                        governing_body='福建省', region='福建', city='福州市',
                                        region_type='1', city_type='1')
        code = AdmissionCode.objects.create(admission_year=year, exam_type=E, university=uni,
                                            project_code='%04d' % (4000 + n),
                                            project_name='_TMP FE6 项目%d' % n)
        am = AdmissionMajorCode.objects.create(admission_code=code, candidate_type=C,
                                               major_code='%03d' % n, major=self.major)
        AdmissionData.objects.create(admission_major=am, planned_enrollment=str(total),
                                     lowest_score='', highest_score='', average_score='',
                                     admission_rank='', tuition_fee='')

    def _mk(self, year, key, status, reviewed=None, suggested=None):
        return ExamYearParam.objects.create(
            exam_type=E, candidate_type=C, admission_year=year, param_key=key,
            status=status, reviewed_value=reviewed, suggested_value=suggested)

    def _seed_sources(self):
        self._seed_rank(REF, 215, 192096)
        self._seed_rank(YEAR, 220, 200000)
        self._seed_plan(REF, PLAN_2025)
        self._seed_plan(YEAR, PLAN_2026)

    # ---------- T1 ----------
    def test_t1_reviewed_delta_used(self):
        self.assertNotEqual(EXP_REVIEWED, EXP_RAW)      # 自证两值有差
        self._seed_sources()
        self._mk(YEAR, 'jc_plan_delta', ExamYearParam.STATUS_REVIEWED, reviewed=DELTA_REVIEWED)

        e = ExamParamCalculator.derive(E, C, YEAR)['params']['k_plan_zhuanke']
        self.assertEqual(e['value'], EXP_REVIEWED)
        self.assertNotEqual(e['value'], EXP_RAW)

    # ---------- T2 ----------
    def test_t2_without_review_keeps_total_diff(self):
        self._seed_sources()
        e = ExamParamCalculator.derive(E, C, YEAR)['params']['k_plan_zhuanke']
        self.assertEqual(e['value'], EXP_RAW)

    # ---------- T3 ----------
    def test_t3_missing_source_but_reviewed_delta(self):
        self._seed_rank(REF, 215, 192096)               # 无任何 AdmissionData
        self._mk(YEAR, 'jc_plan_delta', ExamYearParam.STATUS_REVIEWED, reviewed=DELTA_REVIEWED)

        rep = ExamParamCalculator.derive(E, C, YEAR)
        e = rep['params']['k_plan_zhuanke']
        self.assertEqual(e['status'], 'computed')
        self.assertEqual(e['value'], EXP_REVIEWED)
        self.assertNotIn('no_plan', rep['diag']['notes'])

    # ---------- T4 ----------
    def test_t4_review_triggers_linkage(self):
        self._seed_rank(REF, 215, 192096)
        pending = self._mk(YEAR, 'jc_plan_delta', ExamYearParam.STATUS_NEEDS_MARK)

        client = APIClient()
        client.force_authenticate(user=self.user)
        r = client.post('/workflow/api/exam-params/%d/review/' % pending.pk,
                        {'value': DELTA_REVIEWED, 'note': '_TMP FE6 审定增量触发联动'}, format='json')
        self.assertEqual(r.status_code, 200)

        row = ExamYearParam.objects.get(exam_type=E, candidate_type=C,
                                        admission_year=YEAR, param_key='k_plan_zhuanke')
        self.assertEqual(row.suggested_value, EXP_REVIEWED)