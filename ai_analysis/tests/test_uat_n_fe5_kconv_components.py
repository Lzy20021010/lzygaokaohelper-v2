# -*- coding: utf-8 -*-
"""UAT-N-FE5：计划数据缺失时 k_conversion 用「本科＋专科变化率」审定分量合成（T1–T5）。

T1 双缺 + 两分量审定   ⇒ 0.129629 / computed / components
T2 双缺 + 只审一半     ⇒ None / unavailable / pop_only（区分力）
T3 数据齐 + 分量审定 0.9/0.9 ⇒ 仍 0.05（不等于 1.8，防完备年漂移）
T4 单缺 + 缺侧有审定（本科分量实算有值）⇒ 0.129629 / components
T5 走真实审定接口审分量 ⇒ 2023 主键建议值被自动刷新（验 _LINK_DEPS）

T1–T4 monkeypatch convert_rank 与各依赖取数函数（同 test_uat_n_fe4_kconv_missing.py）；
T5 走真实链路，只造一行 2022 一分一段表使 #8 能进入 degenerate 分支。
造数全部 _TMP 前缀，TestCase 事务回滚，不写生产库、不调 LLM。
"""
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from ai_analysis.services.ExamParamCalculator import ExamParamCalculator
from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
from core_data.models import ScoreRankTable
from workflow.models import ExamYearParam

User = get_user_model()

EXAM, CT, YEAR, REF = 'GK', 'WL', 2023, 2022
BENKE, ZHUANKE = 0.049543, 0.080086


def _fake_convert(stats_payload):
    def _inner(rank, exam_type, candidate_type, from_year, to_year,
               stats=None, k_override=None, dep_overrides=None,
               plan_delta_override=None, province='FJ'):
        if stats is not None:
            stats.update(stats_payload)
        return 1
    return _inner


def _derive_with(stats_payload):
    patches = [
        mock.patch.object(ScoreRankConverter, 'has_table', lambda *a, **k: True),
        mock.patch.object(ScoreRankConverter, '_total', lambda *a, **k: 100000),
        mock.patch.object(ScoreRankConverter, '_batch_line_rank', lambda *a, **k: 50000),
        mock.patch.object(ScoreRankConverter, '_jc_plan_total', lambda *a, **k: 1000),
        mock.patch.object(ExamParamCalculator, '_benke_row', lambda *a, **k: (450, 50000)),
        mock.patch.object(ExamParamCalculator, '_collect', lambda *a, **k: ([100], 0)),
        mock.patch.object(ScoreRankConverter, 'convert_rank', _fake_convert(stats_payload)),
    ]
    for p in patches:
        p.start()
    try:
        return ExamParamCalculator.derive(EXAM, CT, YEAR, REF)
    finally:
        for p in reversed(patches):
            p.stop()


class UatNFe5KconvComponentsTest(TestCase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.user = User.objects.create_user(username='_TMP_fe5_sa', password='x', role='SA')

    def setUp(self):
        ScoreRankConverter.clear_cache()
        self.addCleanup(ScoreRankConverter.clear_cache)

    def _mk_param(self, key, value, status=ExamYearParam.STATUS_REVIEWED, year=YEAR):
        return ExamYearParam.objects.create(
            exam_type=EXAM, candidate_type=CT, admission_year=year, param_key=key,
            status=status, reviewed_value=value if status == ExamYearParam.STATUS_REVIEWED else None,
            suggested_value=value)

    # ---------- T1 双缺 + 两分量审定 ----------
    def test_t1_dual_missing_composes_components(self):
        self._mk_param('k_plan_benke', BENKE)
        self._mk_param('k_plan_zhuanke', ZHUANKE)
        out = _derive_with({
            'no_batch_line': 1, 'no_plan': 1,
            'diag': {'k_plan': 0.0, 'k_pop': 0.19031, 'k_used': 0.0},
        })
        e = out['params']['k_conversion']
        self.assertEqual(e['value'], 0.129629)
        self.assertEqual(e['status'], 'computed')
        self.assertEqual(e['k_mode'], 'components')
        self.assertIn('0.049543', e['source'])
        self.assertIn('0.080086', e['source'])

    # ---------- T2 双缺 + 只审一半（区分力） ----------
    def test_t2_dual_missing_half_reviewed_stays_none(self):
        self._mk_param('k_plan_benke', BENKE)
        out = _derive_with({
            'no_batch_line': 1, 'no_plan': 1,
            'diag': {'k_plan': 0.0, 'k_pop': 0.19031, 'k_used': 0.0},
        })
        e = out['params']['k_conversion']
        self.assertIsNone(e['value'])
        self.assertEqual(e['status'], 'unavailable')
        self.assertEqual(e['k_mode'], 'pop_only')

    # ---------- T3 数据齐时不得漂移 ----------
    def test_t3_complete_data_ignores_components(self):
        self._mk_param('k_plan_benke', 0.9)
        self._mk_param('k_plan_zhuanke', 0.9)
        out = _derive_with({'diag': {'k_plan': 0.05, 'k_pop': 0.1, 'k_used': 0.05}})
        e = out['params']['k_conversion']
        self.assertEqual(e['value'], 0.05)
        self.assertNotEqual(e['value'], 1.8)
        self.assertEqual(e['status'], 'computed')
        self.assertIsNone(e.get('k_mode'))

    # ---------- T4 单缺 + 缺侧有审定 ----------
    def test_t4_partial_missing_composes(self):
        self._mk_param('k_plan_zhuanke', ZHUANKE)
        out = _derive_with({
            'no_plan': 1,
            'diag': {'k_plan': 0.0, 'k_plan_benke': BENKE, 'k_pop': 0.1, 'k_used': 0.0},
        })
        e = out['params']['k_conversion']
        self.assertEqual(e['value'], 0.129629)
        self.assertEqual(e['k_mode'], 'components')

    # ---------- T5 审定分量触发联动（验 _LINK_DEPS） ----------
    def test_t5_review_component_triggers_linkage(self):
        ScoreRankTable.objects.create(
            province='FJ', exam_type=EXAM, candidate_type=CT, admission_year=REF,
            score=200, count=None, cumulative=100000, source='official',
            remark='_TMP_FE5 联动种子', batch_line='')
        ScoreRankConverter.clear_cache()

        pending = self._mk_param('k_plan_benke', BENKE, status=ExamYearParam.STATUS_NEEDS_MARK)
        self._mk_param('k_plan_zhuanke', ZHUANKE)

        client = APIClient()
        client.force_authenticate(user=self.user)
        r = client.post('/workflow/api/exam-params/%d/review/' % pending.pk,
                        {'value': BENKE, 'note': '_TMP FE5 审定分量触发联动'}, format='json')
        self.assertEqual(r.status_code, 200)

        conv = ExamYearParam.objects.get(exam_type=EXAM, candidate_type=CT,
                                         admission_year=YEAR, param_key='k_conversion')
        self.assertEqual(conv.suggested_value, 0.129629)
        self.assertEqual(conv.status, ExamYearParam.STATUS_AUTO)
