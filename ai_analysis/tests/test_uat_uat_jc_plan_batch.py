# -*- coding: utf-8 -*-
"""W22 回归：专科批计划按专业代码批次（AMC.batch）统计，ZT 不并入，空批次走排除退路。"""
from django.test import TestCase

from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
from core_data.models import AdmissionCode, AdmissionData, AdmissionMajorCode, University


class JcPlanBatchTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.uni = University.objects.create(
            school_code='10001', name='计划探针大学', governing_body='教育部',
            region='福建', city='福州',
        )

    def setUp(self):
        ScoreRankConverter.clear_cache()

    def _plan(self, code, batch, enrollment):
        ac = AdmissionCode.objects.create(
            admission_year=2025, exam_type='GK', university=self.uni,
            project_code=code, project_name='项目%s' % code,
            province='FJ', batch=batch,
        )
        amc = AdmissionMajorCode.objects.create(
            admission_code=ac, candidate_type='WL', major_code='001', batch=batch,
        )
        AdmissionData.objects.create(
            admission_major=amc, planned_enrollment=str(enrollment), tuition_fee='0',
        )

    def test_zk_only(self):
        self._plan('0001', 'BK', 900)
        self._plan('0002', 'ZK', 100)
        self.assertEqual(ScoreRankConverter._jc_plan_total('GK', 'WL', 2025), 100)

    def test_zt_excluded(self):
        self._plan('0001', 'BK', 900)
        self._plan('0002', 'ZK', 100)
        self._plan('0003', 'ZT', 50)
        self.assertEqual(ScoreRankConverter._jc_plan_total('GK', 'WL', 2025), 100)

    def test_all_blank_fallback(self):
        self._plan('0011', '', 10)
        self._plan('0012', '', 20)
        self._plan('0013', '', 30)
        self.assertEqual(ScoreRankConverter._jc_plan_total('GK', 'WL', 2025), 60)

    def test_mixed_fallback_excludes_zt(self):
        self._plan('0021', '', 30)
        self._plan('0022', 'BK', 900)
        self._plan('0023', 'ZT', 50)
        self.assertEqual(ScoreRankConverter._jc_plan_total('GK', 'WL', 2025), 30)

    def test_cache_version_bit(self):
        self._plan('0031', 'ZK', 100)
        self.assertEqual(ScoreRankConverter._jc_plan_total('GK', 'WL', 2025), 100)
        self._plan('0032', 'ZK', 100)
        # 未清缓存：仍返回旧值
        self.assertEqual(ScoreRankConverter._jc_plan_total('GK', 'WL', 2025), 100)
        self.assertNotIn(('jc', 'GK', 'WL', 2025), ScoreRankConverter._plan_cache)
        self.assertIn(('jc2', 'FJ', 'GK', 'WL', 2025), ScoreRankConverter._plan_cache)
        ScoreRankConverter.clear_cache()
        self.assertEqual(ScoreRankConverter._jc_plan_total('GK', 'WL', 2025), 200)
