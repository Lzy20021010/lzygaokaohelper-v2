# -*- coding: utf-8 -*-
"""UAT-N-FE4：计划数据缺失时 k_conversion 不得用 k_pop 冒充。

T1 双缺（本科线位次 + 专科计划全缺）⇒ value=None / status=unavailable / k_mode=pop_only，
   且不得等于 diag['k_pop']（修复前为 -0.175638，必红）。
T2 单缺（仅 no_plan）⇒ value=None / status=unavailable / k_mode=plan_partial。
T3 齐全 ⇒ value=0.05 / status=computed / k_mode 为 None。

全部 monkeypatch ScoreRankConverter.convert_rank，不依赖库内业务数据；
其余依赖键（has_table/_total/_batch_line_rank/_jc_plan_total/_benke_row/_collect）
一并 patch 成固定值。TestCase 事务回滚，不写生产库。
"""
from unittest import mock

from django.test import TestCase

from ai_analysis.services.ExamParamCalculator import ExamParamCalculator
from ai_analysis.services.ScoreRankConverter import ScoreRankConverter

EXAM, CT, YEAR, REF = 'GK', 'WL', 2023, 2022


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


class UatNFe4KconvMissingTest(TestCase):

    def test_t1_dual_missing_never_uses_k_pop(self):
        out = _derive_with({
            'no_batch_line': 1, 'no_plan': 1,
            'diag': {'k_plan': 0.0, 'k_pop': -0.175638, 'k_used': 0.0},
        })
        e = out['params']['k_conversion']
        self.assertIsNone(e['value'])
        self.assertEqual(e['status'], 'unavailable')
        self.assertEqual(e['k_mode'], 'pop_only')
        self.assertNotEqual(e['value'], -0.175638)
        self.assertIn('无法计算本专科招生计划变化率', e['source'])

    def test_t2_partial_missing_unavailable(self):
        out = _derive_with({
            'no_plan': 1,
            'diag': {'k_plan': 0.05, 'k_pop': 0.1, 'k_used': 0.05},
        })
        e = out['params']['k_conversion']
        self.assertIsNone(e['value'])
        self.assertEqual(e['status'], 'unavailable')
        self.assertEqual(e['k_mode'], 'plan_partial')

    def test_t3_complete_uses_k_used(self):
        out = _derive_with({'diag': {'k_plan': 0.05, 'k_pop': 0.1, 'k_used': 0.05}})
        e = out['params']['k_conversion']
        self.assertEqual(e['value'], 0.05)
        self.assertEqual(e['status'], 'computed')
        self.assertIsNone(e.get('k_mode'))
