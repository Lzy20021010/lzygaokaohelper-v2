# -*- coding: utf-8 -*-
"""BE-W21-47：批次校验接线与目录索引（代码为键、名字多值）。"""
from datetime import date

from django.test import TestCase

from ai_analysis.serializers.DemandAnalysisSerializer import DemandAnalysisRequestSerializer
from ai_analysis.services.MajorCatalogIndex import (
    DEFAULT_LEVELS, get_major_index, levels_for_batch, resolve_major_name,
)
from common.utils.CacheManager import CacheManager
from core_data.models import MajorCatalog
from workflow.models import Student


class BatchWiringTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.student = Student.objects.create(
            name='批次探针', exam_type='GK', candidate_type='WL',
            admission_year=2025, exam_province='FJ', score='400',
            order_date=date(2025, 6, 1),
        )

    def _payload(self, **over):
        data = {'student_id': self.student.pk, 'text': '想报电子商务专业，专科批'}
        data.update(over)
        return data

    def test_bk_rejected_when_switch_off(self):
        s = DemandAnalysisRequestSerializer(data=self._payload(batch='BK'))
        self.assertFalse(s.is_valid())
        self.assertIn('本科批暂未开放', s.errors['batch'][0])

    def test_zk_accepted(self):
        s = DemandAnalysisRequestSerializer(data=self._payload(batch='ZK'))
        self.assertTrue(s.is_valid(), s.errors)

    def test_default_batch_accepted(self):
        s = DemandAnalysisRequestSerializer(data=self._payload())
        self.assertTrue(s.is_valid(), s.errors)

    def test_zt_rejected(self):
        s = DemandAnalysisRequestSerializer(data=self._payload(batch='ZT'))
        self.assertFalse(s.is_valid())
        self.assertIn('batch', s.errors)

    def test_index_code_keyed_multi_name(self):
        MajorCatalog.objects.create(major_code='530701', education_level='JC', major_name='电子商务', major_category='财经商贸大类', sub_category='电子商务类')
        MajorCatalog.objects.create(major_code='120801', education_level='OG', major_name='电子商务', major_category='管理学', sub_category='电子商务类')
        MajorCatalog.objects.create(major_code='330701', education_level='VG', major_name='电子商务', major_category='职业本科大类', sub_category='电子商务类')
        CacheManager.delete(CacheManager.get_key('core_data', 'major', 'catalog_index_v2'))
        idx = get_major_index()
        self.assertNotIn('names', idx)
        self.assertEqual(set(idx['by_code']), {'530701', '120801', '330701'})
        self.assertEqual(len(idx['by_name']['电子商务']), 3)
        self.assertGreaterEqual(idx['ambiguous'], 1)
        self.assertEqual(resolve_major_name('电子商务'), ('财经商贸大类', '电子商务类'))
        self.assertEqual(resolve_major_name('电子商务', levels=('JC',)), ('财经商贸大类', '电子商务类'))
        self.assertEqual(resolve_major_name('电子商务', levels=('OG',)), ('管理学', '电子商务类'))
        self.assertEqual(resolve_major_name('电子商务', levels=('VG',)), ('职业本科大类', '电子商务类'))
        self.assertIsNone(resolve_major_name('电子商务', levels=('OG', 'VG')))
        self.assertIsNone(resolve_major_name('不存在的专业'))

    def test_levels_for_batch(self):
        self.assertEqual(levels_for_batch('BK'), ('OG', 'VG'))
        self.assertEqual(levels_for_batch('ZK'), ('JC',))
        self.assertEqual(levels_for_batch('ZT'), ('JC',))
        self.assertEqual(levels_for_batch(None), ('JC',))
        self.assertEqual(levels_for_batch(''), ('JC',))
        self.assertEqual(DEFAULT_LEVELS, ('JC',))
