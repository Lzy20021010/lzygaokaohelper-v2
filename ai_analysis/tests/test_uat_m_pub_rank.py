# -*- coding: utf-8 -*-
"""UAT-M：二征字段恢复 + 公办三线自动算（T1–T6）。

造数全部 `_TMP` 前缀/备注 + TestCase 事务回滚；不碰生产库、不调 LLM。
数值锚点取自生产库实测（词 §六-4）：
  2023/2024 本科线位次 101225 / 111573；省内公办计划 17397 / 23548；
  二征反解值：2022 年度 2465、2023 年度 3125。
  🔴 UAT-N 口径：二征是「本年度」参数，y 年常规线扣的是 y−1 那一行
  ⇒ 2023 常规线 = 101225 + 17397 − 2465(2022 行) = 116157；
    2024 常规线 = 111573 + 23548 − 3125(2023 行) = 131996。
"""
from io import StringIO

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from rest_framework.test import APIClient

from ai_analysis.services.ExamParamCalculator import ExamParamCalculator
from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
from core_data.models import (AdmissionCode, AdmissionData, AdmissionMajorCode,
                              MajorCatalog, ScoreRankTable, University)
from workflow.models import ExamYearParam

User = get_user_model()

E, C = 'GK', 'WL'
BENKE_2023, BENKE_2024 = 101225, 111573
PLAN_2023, PLAN_2024 = 17397, 23548
SEC_2024 = 3125
REG_2024 = BENKE_2024 + PLAN_2024 - SEC_2024          # 131996
RANK_370, RANK_351 = 140000, 145000                   # 一分一段表种子锚点
RECALC_URL = '/workflow/api/exam-params/recalculate/'


class UatMPubRankTest(TestCase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        rows = [
            (2023, 200, 165202, 'NB', 7),        # T(2023)
            (2023, 351, RANK_351, 'NB', 368),
            (2023, 370, RANK_370, 'NB', 452),
            (2023, 431, BENKE_2023, 'BK', 681),
            (2024, 200, 180574, 'NB', 8),
            (2024, 449, BENKE_2024, 'BK', 732),
            (2026, 220, 200000, 'NB', 1),
            (2026, 445, 120000, 'BK', 1),   # 有本科线、无招生计划 ⇒ T4 降级
        ]
        ScoreRankTable.objects.bulk_create([
            ScoreRankTable(province='FJ', exam_type=E, candidate_type=C,
                           admission_year=y, score=s, count=cnt, cumulative=cum,
                           remark='_TMP_UAT-M 三线测试种子', batch_line=bl)
            for (y, s, cum, bl, cnt) in rows
        ])
        cls.major = MajorCatalog.objects.create(
            major_code='980003', major_name='_TMP 三线测试专业',
            major_category='_TMP 测试大类', sub_category='_TMP 测试小类')
        cls.sa = User.objects.create_user(username='_TMP_uatm_sa', password='x', role='SA')
        cls.cs = User.objects.create_user(username='_TMP_uatm_cs', password='x', role='CS')

    def setUp(self):
        ScoreRankConverter.clear_cache()
        self.addCleanup(ScoreRankConverter.clear_cache)
        self._seq = 0
        self.client = APIClient()

    # ---------- 造数 ----------
    def _mk_plan(self, year, planned, edu='UG', target_region=None, lowest=''):
        """造一行省内公办招生计划（PU + 福建）；edu: UG=本科 / JC=专科。"""
        self._seq += 1
        n = self._seq
        uni = University.objects.create(
            school_code='%05d' % (70000 + n), name='_TMP 公办院校%d' % n,
            school_nature='PU', education_level=edu, governing_body='福建省',
            region='福建', city='福州市', region_type='1', city_type='1')
        code = AdmissionCode.objects.create(
            admission_year=year, exam_type=E, university=uni,
            project_code='%04d' % (2000 + n), project_name='_TMP 项目%d' % n)
        am = AdmissionMajorCode.objects.create(
            admission_code=code, candidate_type=C, major_code='%03d' % n,
            major=self.major, target_region=target_region)
        AdmissionData.objects.create(
            admission_major=am, planned_enrollment=str(planned), lowest_score=lowest,
            highest_score='', average_score='', admission_rank='', tuition_fee='')
        return am

    def _mk_param(self, year, key, status, reviewed=None, suggested=None):
        return ExamYearParam.objects.create(
            exam_type=E, candidate_type=C, admission_year=year, param_key=key,
            status=status, reviewed_value=reviewed, suggested_value=suggested)

    # ---------- T1 常规线含二征 ----------
    def test_t1_regular_line_deducts_second_round(self):
        # ① 计划/二征双缺 ⇒ None + unavailable（不得写本科位次本身）
        v0, _s0, st0 = ExamParamCalculator._pub_regular(E, C, 2023)
        self.assertIsNone(v0)
        self.assertEqual(st0, 'unavailable')
        self.assertNotEqual(v0, 118622)

        # ② 计划 17397（UG 10000 + JC 7397 ⇒ 证明"不限学历层次"）；二征未录入 ⇒ 按 0 计
        #    🔴 UAT-N：二征不再降级 needs_mark，缺值按 0（Lzy「一般取建议值0」）
        self._mk_plan(2023, 10000, edu='UG')
        self._mk_plan(2023, 7397, edu='JC')
        v1, _s1, st1 = ExamParamCalculator._pub_regular(E, C, 2023)
        self.assertEqual(v1, 118622)          # 101225 + 17397 − 0
        self.assertEqual(st1, 'computed')

        # ③ 🔴 UAT-N：二征是「本年度」参数，2023 年常规线扣的是 2022 那一行
        #    ⇒ 2465 必须造在 2022 行
        self._mk_param(2022, 'second_round_plan_delta',
                       ExamYearParam.STATUS_REVIEWED, reviewed=2465, suggested=None)
        v2, src2, st2 = ExamParamCalculator._pub_regular(E, C, 2023)
        self.assertEqual(v2, 116157)          # 101225 + 17397 − 2465
        self.assertEqual(st2, 'computed')
        self.assertIn('17397', src2)

        # ④ 反向自证：当年行不影响当年（若实现误读 year 而非 year−1，此断言必红 ⇒ 108622）
        self._mk_param(2023, 'second_round_plan_delta',
                       ExamYearParam.STATUS_REVIEWED, reviewed=9999, suggested=None)
        v3, _s3, _t3 = ExamParamCalculator._pub_regular(E, C, 2023)
        self.assertEqual(v3, 116157)

    # ---------- T2 剔定向 ----------
    def test_t2_excludes_targeted_region(self):
        self._mk_plan(2023, 100, edu='JC', target_region='南平', lowest='351')
        self._mk_plan(2023, 100, edu='JC', target_region='', lowest='370')
        self._mk_plan(2023, 100, edu='JC', target_region=None, lowest='380')
        v, _src, st = ExamParamCalculator._pub_actual_low(E, C, 2023)
        self.assertEqual(st, 'computed')
        self.assertEqual(v, RANK_370)          # 370 分 → 140000
        self.assertNotEqual(v, RANK_351)       # 定向行 351 分 → 145000（必须被剔除）

    # ---------- T3 递推 ----------
    def test_t3_historical_low_recursion(self):
        self._mk_plan(2024, PLAN_2024, edu='UG')
        # 🔴 UAT-N：2024 年常规线扣的是 2023 行（当年行不参与）
        self._mk_param(2023, 'second_round_plan_delta',
                       ExamYearParam.STATUS_REVIEWED, reviewed=SEC_2024)
        self._mk_param(2023, 'pub_regular_rank',
                       ExamYearParam.STATUS_REVIEWED, reviewed=100000)
        self._mk_param(2023, 'pub_actual_low_rank',
                       ExamYearParam.STATUS_REVIEWED, reviewed=150000)

        rep = ExamParamCalculator.derive(E, C, 2024)
        reg = rep['params']['pub_regular_rank']['value']
        self.assertEqual(reg, REG_2024)
        low = rep['params']['pub_low_rank']['value']
        self.assertEqual(low, reg + (150000 - 100000))
        self.assertGreater(low, reg)

    # ---------- T4 计划缺失降级 ----------
    def test_t4_missing_plan_degrades(self):
        call_command('derive_exam_params', exam_type=E, candidate_type=C, year=2026,
                     stdout=StringIO())
        row = ExamYearParam.objects.get(exam_type=E, candidate_type=C,
                                        admission_year=2026, param_key='pub_regular_rank')
        self.assertIsNone(row.suggested_value)
        self.assertEqual(row.status, ExamYearParam.STATUS_NEEDS_MARK)
        self.assertNotEqual(row.suggested_value, 120000)   # 不得落本科位次本身

    # ---------- T5 权限 ----------
    def test_t5_recalc_permission(self):
        body = {'exam_type': E, 'candidate_type': C, 'year': 2023}
        self.client.force_authenticate(user=self.cs)
        r1 = self.client.post(RECALC_URL, body, format='json')
        self.assertEqual(r1.status_code, 403)
        self.client.force_authenticate(user=self.sa)
        r2 = self.client.post(RECALC_URL, body, format='json')
        self.assertEqual(r2.status_code, 200)
        self.assertIn('updated', r2.data)

    # ---------- T6 审定值优先 ----------
    def test_t6_reviewed_value_wins(self):
        self._mk_plan(2024, PLAN_2024, edu='UG')
        # 🔴 UAT-N：同上，2024 年消费 2023 行
        self._mk_param(2023, 'second_round_plan_delta',
                       ExamYearParam.STATUS_REVIEWED, reviewed=SEC_2024)
        self._mk_param(2023, 'pub_regular_rank', ExamYearParam.STATUS_REVIEWED,
                       reviewed=30537, suggested=99999)
        self._mk_param(2023, 'pub_actual_low_rank', ExamYearParam.STATUS_REVIEWED,
                       reviewed=56344, suggested=1)

        rep = ExamParamCalculator.derive(E, C, 2024)
        self.assertEqual(rep['params']['pub_regular_rank']['value'], REG_2024)
        self.assertEqual(rep['params']['pub_low_rank']['value'],
                         REG_2024 + (56344 - 30537))
