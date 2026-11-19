# -*- coding: utf-8 -*-
"""BE-W21-44：招生数据省份/批次建模、专业组三字段与导入链定位。"""
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from core_data.models import AdmissionCode, AdmissionMajorCode, University
from core_data.resources.AdmissionMajorCodeResource import AdmissionMajorCodeResource


class BatchGroupTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.uni = University.objects.create(
            school_code='10001', name='探针大学', governing_body='教育部',
            region='福建', city='福州',
        )
        cls.uni2 = University.objects.create(
            school_code='10002', name='探针学院', governing_body='教育部',
            region='江苏', city='南京',
        )

    def _ac(self, **kw):
        data = dict(admission_year=2025, exam_type='GK', university=self.uni,
                    project_code='0001', project_name='项目', province='FJ', batch='ZK')
        data.update(kw)
        return AdmissionCode.objects.create(**data)

    def _amc_row(self, **over):
        row = {
            '招生年份': 2025,
            '考试类型': '普通高考',
            '招生项目代码': '0001',
            '招生项目名称': '项目',
            '招生院校': '探针大学',
            '招生省份': '福建',
            '招生批次': '本科批',
            '考生类别': '物理组',
            '招生专业代码': '001',
            '招生专业名称': '',
            '专业组代号': '500',
        }
        row.update(over)
        return row

    def test_same_code_different_province(self):
        self._ac(province='FJ')
        self._ac(province='JS')
        self.assertEqual(AdmissionCode.objects.count(), 2)

    def test_same_code_different_batch(self):
        self._ac(batch='BK')
        self._ac(batch='ZK')
        self.assertEqual(AdmissionCode.objects.count(), 2)

    def test_same_six_columns_raises(self):
        self._ac()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._ac()

    def test_amc_different_group_code(self):
        ac = self._ac()
        AdmissionMajorCode.objects.create(admission_code=ac, candidate_type='WL', major_code='001', group_code='500')
        AdmissionMajorCode.objects.create(admission_code=ac, candidate_type='WL', major_code='001', group_code='501')
        self.assertEqual(AdmissionMajorCode.objects.count(), 2)

    def test_amc_same_four_columns_raises(self):
        ac = self._ac()
        AdmissionMajorCode.objects.create(admission_code=ac, candidate_type='WL', major_code='001', group_code='500')
        with self.assertRaises(IntegrityError), transaction.atomic():
            AdmissionMajorCode.objects.create(admission_code=ac, candidate_type='WL', major_code='001', group_code='500')

    def test_import_chain_three_states(self):
        res = AdmissionMajorCodeResource()
        row_fj = self._amc_row()
        res.before_import_row(row_fj)
        row_js = self._amc_row(**{'招生省份': '江苏'})
        res.before_import_row(row_js)
        self.assertNotEqual(row_fj['admission_code'], row_js['admission_code'])

        existing_ve = self._ac(exam_type='VE', project_code='0002', batch='ZK', project_name='VE项目')
        before = AdmissionCode.objects.count()
        self.assertFalse(AdmissionCode.objects.filter(exam_type='VE').exclude(pk=existing_ve.pk).exists())
        row_ve = self._amc_row(**{'考试类型': '高职分类考试', '招生项目代码': '0002',
                                  '招生项目名称': 'VE项目', '考生类别': '面向高中生类'})
        row_ve.pop('招生批次')
        res.before_import_row(row_ve)
        self.assertEqual(row_ve['admission_code'], existing_ve.pk)
        self.assertEqual(AdmissionCode.objects.count(), before)

        before = AdmissionCode.objects.count()
        row_gk = self._amc_row(**{'招生项目代码': '9999'})
        row_gk.pop('招生批次')
        with self.assertRaises(ValueError):
            res.before_import_row(row_gk)
        self.assertEqual(AdmissionCode.objects.count(), before)

    def test_model_batch_required_for_gk(self):
        base = dict(admission_year=2025, university=self.uni, project_code='0001', project_name='项目', province='FJ')
        with self.assertRaises(ValidationError):
            AdmissionCode(exam_type='GK', batch='', **base).full_clean()
        AdmissionCode(exam_type='VE', batch='', **base).full_clean()
        AdmissionCode(exam_type='GK', batch='ZK', **base).full_clean()

    def test_zt_only_fujian_at_import(self):
        res = AdmissionMajorCodeResource()
        row_fj = self._amc_row(**{'招生批次': '专科提前批'})
        res.before_import_row(row_fj)
        self.assertEqual(AdmissionCode.objects.get(pk=row_fj['admission_code']).batch, 'ZT')

        before = AdmissionCode.objects.count()
        row_js = self._amc_row(**{'招生批次': '专科提前批', '招生省份': '江苏'})
        with self.assertRaises(ValueError):
            res.before_import_row(row_js)
        self.assertEqual(AdmissionCode.objects.count(), before)

        AdmissionCode(exam_type='GK', batch='ZT', admission_year=2025, university=self.uni,
                      project_code='0003', project_name='p', province='FJ').full_clean()
