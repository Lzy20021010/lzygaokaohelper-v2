# -*- coding: utf-8 -*-
"""BE-W21-48：批次代号统一 BK／ZK／ZT 的闭集、解析与迁移幂等。"""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

from django.apps import apps
from django.core.exceptions import ValidationError
from django.test import TestCase

from ai_analysis.services import BatchResolver
from ai_analysis.services.BatchResolver import _benke_line, assert_batch_allowed, resolve_allowed_batches
from core_data.models import ScoreRankTable

MIG_PATH = Path(__file__).resolve().parents[2] / 'core_data' / 'migrations' / '0047_scoreranktable_batch_code.py'


def _load_migration():
    spec = importlib.util.spec_from_file_location('mig_be48_0047', str(MIG_PATH))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class BatchCodeTest(TestCase):
    def _student(self, score=400, province='FJ'):
        return SimpleNamespace(exam_type='GK', candidate_type='WL', admission_year=2025,
                               score=score, exam_province=province)

    def _seed(self, score, cumulative, batch_line, year=2025):
        return ScoreRankTable.objects.create(
            province='FJ', exam_type='GK', candidate_type='WL', admission_year=year,
            score=score, count=1, cumulative=cumulative, batch_line=batch_line,
        )

    def test_constants_closed_set(self):
        self.assertEqual(BatchResolver.BATCH_BK, 'BK')
        self.assertEqual(BatchResolver.BATCH_ZK, 'ZK')
        self.assertFalse(hasattr(BatchResolver, 'BATCH_UG'))
        self.assertFalse(hasattr(BatchResolver, 'BATCH_JC'))

    def test_allowed_values_and_zt_rejected(self):
        self._seed(450, 6000, 'BK')
        stu = self._student(score=400)
        info = resolve_allowed_batches(stu)
        self.assertEqual(info['computed'], ['ZK'])
        self.assertEqual(info['allowed'], ['ZK'])
        with self.assertRaises(ValueError):
            assert_batch_allowed(stu, 'BK')
        with self.assertRaises(ValueError):
            assert_batch_allowed(stu, 'ZT')

    def test_benke_line_reads_bk_only(self):
        row = self._seed(450, 6000, 'BK')
        self.assertEqual(_benke_line(self._student()), 450)
        ScoreRankTable.objects.filter(pk=row.pk).update(batch_line='benke')
        self.assertIsNone(_benke_line(self._student()))

    def test_batch_line_rejects_zt(self):
        bad = ScoreRankTable(province='FJ', exam_type='GK', candidate_type='WL',
                             admission_year=2025, score=1, count=1, cumulative=1, batch_line='ZT')
        with self.assertRaises(ValidationError):
            bad.full_clean()

    def test_migration_idempotent(self):
        self._seed(450, 6000, 'benke', year=2023)
        self._seed(440, 6100, 'benke', year=2024)
        self._seed(430, 6200, 'zhuanke', year=2023)
        mig = _load_migration()
        for _ in range(2):
            mig.forwards(apps, None)
            self.assertEqual(ScoreRankTable.objects.filter(batch_line='BK').count(), 2)
            self.assertEqual(ScoreRankTable.objects.filter(batch_line='ZK').count(), 1)
            self.assertEqual(ScoreRankTable.objects.filter(batch_line='benke').count(), 0)
            self.assertEqual(ScoreRankTable.objects.filter(batch_line='zhuanke').count(), 0)
            mig.backwards(apps, None)
            self.assertEqual(ScoreRankTable.objects.filter(batch_line='benke').count(), 2)
            self.assertEqual(ScoreRankTable.objects.filter(batch_line='zhuanke').count(), 1)
        mig.forwards(apps, None)
        self.assertEqual(ScoreRankTable.objects.filter(batch_line='BK').count(), 2)
        self.assertEqual(ScoreRankTable.objects.filter(batch_line='ZK').count(), 1)
