# -*- coding: utf-8 -*-
"""BE-W21-46：省份参数化收口（招生省份 vs 院校所在地双维度）。"""
from django.test import TestCase

from ai_analysis.services.ExamParamCalculator import ExamParamCalculator
from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
from core_data.models import AdmissionCode, AdmissionData, AdmissionMajorCode, University


class ProvinceParamTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.fj_uni = University.objects.create(
            school_code='10001', name='福建探针大学', governing_body='福建省教育厅',
            region='福建', city='福州', school_nature='PU',
        )
        cls.js_uni = University.objects.create(
            school_code='10002', name='江苏探针大学', governing_body='江苏省教育厅',
            region='江苏', city='南京', school_nature='PU',
        )

    def setUp(self):
        ScoreRankConverter.clear_cache()

    def _plan(self, code, province, uni, enrollment, year=2025):
        ac = AdmissionCode.objects.create(
            admission_year=year, exam_type='GK', university=uni,
            project_code=code, project_name='项目%s' % code,
            province=province, batch='ZK',
        )
        amc = AdmissionMajorCode.objects.create(
            admission_code=ac, candidate_type='WL', major_code='001', group_code='',
        )
        AdmissionData.objects.create(
            admission_major=amc, planned_enrollment=str(enrollment), tuition_fee='0',
        )
        return ac

    def test_jc_plan_total_province_isolated(self):
        self._plan('0001', 'FJ', self.fj_uni, 100)
        self._plan('0002', 'JS', self.js_uni, 900)
        self.assertEqual(ScoreRankConverter._jc_plan_total('GK', 'WL', 2025, province='FJ'), 100)
        self.assertEqual(ScoreRankConverter._jc_plan_total('GK', 'WL', 2025, province='JS'), 900)

    def test_fj_pu_plan_two_dimensions(self):
        self._plan('0011', 'FJ', self.fj_uni, 100)
        # JS 院校在 FJ 招生：不属「省内院校」
        self._plan('0012', 'FJ', self.js_uni, 500)
        # FJ 院校但在 JS 招生：不属「本省数据」
        self._plan('0013', 'JS', self.fj_uni, 700)
        val, hit, _sk = ExamParamCalculator._fj_pu_plan('GK', 'WL', 2025, province='FJ')
        self.assertEqual(val, 100)
        self.assertEqual(hit, 1)

    def test_derive_province_param(self):
        self._plan('0021', 'FJ', self.fj_uni, 100)
        self._plan('0022', 'JS', self.js_uni, 900)
        fj = ExamParamCalculator.derive('GK', 'WL', 2025, province='FJ')
        js = ExamParamCalculator.derive('GK', 'WL', 2025, province='JS')
        default = ExamParamCalculator.derive('GK', 'WL', 2025)
        self.assertEqual(fj['params']['jc_plan_total']['value'], 100)
        self.assertEqual(js['params']['jc_plan_total']['value'], 900)
        self.assertEqual(default['params']['jc_plan_total']['value'], 100)

    def test_get_by_year_exam_cached_province(self):
        self._plan('0031', 'FJ', self.fj_uni, 10, year=2033)
        self._plan('0032', 'JS', self.js_uni, 20, year=2033)
        all_rows = AdmissionCode.get_by_year_exam_cached(2033, 'GK')
        fj_rows = AdmissionCode.get_by_year_exam_cached(2033, 'GK', province='FJ')
        fj_rows_again = AdmissionCode.get_by_year_exam_cached(2033, 'GK', province='FJ')
        all_again = AdmissionCode.get_by_year_exam_cached(2033, 'GK')
        self.assertEqual(len(all_rows), 2)
        self.assertEqual(len(fj_rows), 1)
        self.assertEqual(fj_rows[0]['province'], 'FJ')
        self.assertEqual(fj_rows, fj_rows_again)
        self.assertEqual(all_rows, all_again)
