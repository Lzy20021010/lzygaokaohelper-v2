# -*- coding: utf-8 -*-
"""BE-W21-43：一分一段表省份口径统一（FJ／JS）后的查询隔离与闭集校验。"""
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.test import TestCase

from ai_analysis.services.BatchResolver import _benke_line
from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
from core_data.models import ScoreRankTable
from core_data.services.ref_data import load_year_totals


class ProvinceCodeTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        rows = [
            ('FJ', 2025, 600, 1000, 'NB', 1),
            ('FJ', 2025, 500, 5000, 'NB', 1),
            # 江苏 WL 2025：同分不同累计
            ('JS', 2025, 600, 800, 'NB', 1),
            ('JS', 2025, 500, 4000, 'NB', 1),
            # 本科线标记（两省分数不同）
            ('FJ', 2025, 450, 6000, 'BK', 1),
            ('JS', 2025, 460, 4500, 'BK', 1),
            # load_year_totals 用 2024 FJ
            ('FJ', 2024, 600, 100, 'NB', 1),
            ('FJ', 2024, 500, 9000, 'NB', 1),
        ]
        for prov, year, score, cum, bl, cnt in rows:
            ScoreRankTable.objects.create(
                province=prov, exam_type='GK', candidate_type='WL',
                admission_year=year, score=score, count=cnt, cumulative=cum, batch_line=bl,
            )

    def setUp(self):
        ScoreRankConverter.clear_cache()

    def test_score_to_rank_per_province_and_default(self):
        self.assertEqual(ScoreRankConverter.score_to_rank(600, 'GK', 'WL', 2025, province='FJ'), 1000)
        self.assertEqual(ScoreRankConverter.score_to_rank(600, 'GK', 'WL', 2025, province='JS'), 800)
        # 不传 province ⇒ 默认福建
        self.assertEqual(ScoreRankConverter.score_to_rank(600, 'GK', 'WL', 2025), 1000)

    def test_batch_line_rank_per_province(self):
        self.assertEqual(ScoreRankConverter._batch_line_rank('GK', 'WL', 2025, province='FJ'), 6000)
        self.assertEqual(ScoreRankConverter._batch_line_rank('GK', 'WL', 2025, province='JS'), 4500)

    def test_cache_isolation_between_provinces(self):
        for _ in range(2):
            self.assertEqual(ScoreRankConverter.score_to_rank(600, 'GK', 'WL', 2025, province='FJ'), 1000)
            self.assertEqual(ScoreRankConverter.score_to_rank(600, 'GK', 'WL', 2025, province='JS'), 800)
            self.assertEqual(ScoreRankConverter.score_to_rank(600, 'GK', 'WL', 2025, province='JS'), 800)
            self.assertEqual(ScoreRankConverter.score_to_rank(600, 'GK', 'WL', 2025, province='FJ'), 1000)

    def test_province_choices_closed_set(self):
        bad = ScoreRankTable(province='福建', exam_type='GK', candidate_type='WL',
                             admission_year=2025, score=1, count=1, cumulative=1)
        with self.assertRaises(ValidationError):
            bad.full_clean()
        ok = ScoreRankTable(province='FJ', exam_type='GK', candidate_type='WL',
                            admission_year=2025, score=2, count=1, cumulative=2)
        ok.full_clean()

    def test_batch_resolver_uses_student_province(self):
        fj = SimpleNamespace(exam_type='GK', candidate_type='WL', admission_year=2025,
                             exam_province='FJ')
        js = SimpleNamespace(exam_type='GK', candidate_type='WL', admission_year=2025,
                             exam_province='JS')
        self.assertEqual(_benke_line(fj), 450)
        self.assertEqual(_benke_line(js), 460)

    def test_load_year_totals_by_province_code(self):
        self.assertEqual(load_year_totals('GK', ['WL'], [2024], 'FJ'), {('WL', 2024): 9000})
        self.assertEqual(load_year_totals('GK', ['WL'], [2024], '福建'), {})
