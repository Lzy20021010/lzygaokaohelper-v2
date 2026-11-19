# -*- coding: utf-8 -*-
"""BE-W21-47：MajorCatalog 三值层次、代码规则放宽与导入层映射。"""
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from core_data.models import MajorCatalog
from core_data.resources.MajorCatalogResource import MajorCatalogResource


def _mc(code, level='JC', name='专业', cat='大类', sub='小类'):
    return MajorCatalog(major_code=code, education_level=level, major_name=name,
                        major_category=cat, sub_category=sub)


class MajorCatalogLevelTest(TestCase):
    def test_code_validation(self):
        for code in ('020110TK', '520101K', '210101K', '210101', '123456'):
            _mc(code).full_clean()
        for code in ('1234567', '123456TKX', '12345'):
            with self.assertRaises(ValidationError):
                _mc(code).full_clean()

    def test_unique_constraint(self):
        MajorCatalog.objects.create(major_code='120801', education_level='OG', major_name='a', major_category='x', sub_category='y')
        MajorCatalog.objects.create(major_code='120801', education_level='VG', major_name='a', major_category='x', sub_category='y')
        MajorCatalog.objects.create(major_code='120801', education_level='JC', major_name='a', major_category='x', sub_category='y')
        with self.assertRaises(IntegrityError), transaction.atomic():
            MajorCatalog.objects.create(major_code='120801', education_level='OG', major_name='a', major_category='x', sub_category='y')

    def test_resource_level_mapping(self):
        res = MajorCatalogResource()
        cases = {'本科': 'OG', '普通本科': 'OG', '职业本科': 'VG', '专科': 'JC'}
        for raw, code in cases.items():
            row = {'学历层次': raw}
            res.before_import_row(row)
            self.assertEqual(row['学历层次'], code)
        with self.assertRaises(ValueError):
            res.before_import_row({'学历层次': ''})
        with self.assertRaises(ValueError):
            res.before_import_row({'学历层次': '研究生'})
        with self.assertRaises(ValueError):
            res.before_import_row({'学历层次': 'UG'})

    def test_import_id_fields(self):
        self.assertEqual(MajorCatalogResource.Meta.import_id_fields,
                         ['major_code', 'education_level'])

    def test_same_name_across_levels(self):
        MajorCatalog.objects.create(major_code='330701', education_level='VG', major_name='电子商务', major_category='职业本科大类', sub_category='职业本科类')
        MajorCatalog.objects.create(major_code='120801', education_level='OG', major_name='电子商务', major_category='管理学', sub_category='电子商务类')
        MajorCatalog.objects.create(major_code='530701', education_level='JC', major_name='电子商务', major_category='财经商贸大类', sub_category='电子商务类')
        self.assertEqual(MajorCatalog.objects.filter(major_name='电子商务').count(), 3)
