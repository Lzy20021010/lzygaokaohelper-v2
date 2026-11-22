# -*- coding: utf-8 -*-
"""W22 回归：招生项目省份／多批次、专业代码批次、专业组校验与导入链定位。"""
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from core_data.models import AdmissionCode, AdmissionMajorGroup, University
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
                    project_code='0001', project_name='项目', province='FJ', batch='BK')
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
        }
        row.update(over)
        return row

    def test_same_code_different_province(self):
        self._ac(province='FJ')
        self._ac(province='JS')
        self.assertEqual(AdmissionCode.objects.count(), 2)

    def test_same_code_multi_batch_single_row(self):
        ac = self._ac(batch='BK')
        ac.batch = 'ZK,BK'
        ac.full_clean()
        ac.save()
        self.assertEqual(AdmissionCode.objects.count(), 1)
        stored = AdmissionCode.objects.get(pk=ac.pk)
        self.assertEqual(stored.batch, 'BK,ZK')
        self.assertEqual(stored.batch_text, '本科批、专科批')

    def test_same_key_columns_raises(self):
        self._ac()
        with self.assertRaises(IntegrityError), transaction.atomic():
            self._ac()

    def test_model_batch_required(self):
        base = dict(admission_year=2025, university=self.uni,
                    project_code='0001', project_name='项目', province='FJ')
        with self.assertRaises(ValidationError):
            AdmissionCode(exam_type='GK', batch='', **base).full_clean()
        with self.assertRaises(ValidationError):
            AdmissionCode(exam_type='VE', batch='', **base).full_clean()
        AdmissionCode(exam_type='GK', batch='BK,ZK', **base).full_clean()
        AdmissionCode(exam_type='VE', batch='ZK', **base).full_clean()

    def test_zt_rejected_outside_fujian(self):
        with self.assertRaises(ValidationError):
            AdmissionCode(exam_type='GK', batch='ZT', admission_year=2025,
                          university=self.uni2, project_code='0004',
                          project_name='p', province='JS').full_clean()
        AdmissionCode(exam_type='GK', batch='ZT', admission_year=2025,
                      university=self.uni, project_code='0005',
                      project_name='p', province='FJ').full_clean()

    def test_import_chain_requires_existing_project(self):
        ac_fj = self._ac(batch='BK')
        ac_js = self._ac(province='JS', university=self.uni2, batch='BK')
        ac_ve = self._ac(exam_type='VE', project_code='0002',
                         project_name='VE项目', batch='ZK')

        # 本科批导入必须能定位到专业组：先备好对应的物理组专业组
        AdmissionMajorGroup.objects.create(
            admission_code=ac_fj, candidate_type='WL',
            group_code='500', subject_requirement='化学,生物')
        AdmissionMajorGroup.objects.create(
            admission_code=ac_js, candidate_type='WL',
            group_code='50', subject_requirement='化学,生物')

        res = AdmissionMajorCodeResource()

        row_fj = self._amc_row(**{'专业组代号': '500'})
        res.before_import_row(row_fj)
        self.assertEqual(row_fj['admission_code'], ac_fj.pk)
        self.assertEqual(row_fj['招生批次'], 'BK')

        row_js = self._amc_row(**{'招生省份': '江苏', '招生院校': '探针学院',
                                      '专业组代号': '50'})
        res.before_import_row(row_js)
        self.assertEqual(row_js['admission_code'], ac_js.pk)

        row_ve = self._amc_row(**{'考试类型': '高职分类考试', '招生项目代码': '0002',
                                  '招生项目名称': 'VE项目', '考生类别': '面向高中生类'})
        row_ve.pop('招生批次')
        res.before_import_row(row_ve)
        self.assertEqual(row_ve['admission_code'], ac_ve.pk)
        self.assertEqual(row_ve['招生批次'], 'ZK')

        row_missing = self._amc_row(**{'招生项目代码': '9999'})
        with self.assertRaises(ValueError):
            res.before_import_row(row_missing)

        row_gk_no_batch = self._amc_row()
        row_gk_no_batch.pop('招生批次')
        with self.assertRaises(ValueError):
            res.before_import_row(row_gk_no_batch)


class MajorGroupValidationTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.uni = University.objects.create(
            school_code='10001', name='探针大学', governing_body='教育部',
            region='福建', city='福州',
        )
        cls.uni_js = University.objects.create(
            school_code='10002', name='探针学院', governing_body='教育部',
            region='江苏', city='南京',
        )
        cls.ac_bk = AdmissionCode.objects.create(
            admission_year=2025, exam_type='GK', university=cls.uni,
            project_code='0001', project_name='本科项目', province='FJ', batch='BK',
        )
        cls.ac_zk = AdmissionCode.objects.create(
            admission_year=2025, exam_type='GK', university=cls.uni,
            project_code='0002', project_name='专科项目', province='FJ', batch='ZK',
        )
        cls.ac_js = AdmissionCode.objects.create(
            admission_year=2025, exam_type='GK', university=cls.uni_js,
            project_code='0003', project_name='江苏项目', province='JS', batch='BK',
        )

    def _group(self, **over):
        data = dict(admission_code=self.ac_bk, candidate_type='WL',
                    group_code='500', subject_requirement='化学,生物')
        data.update(over)
        return AdmissionMajorGroup(**data)

    def test_valid_group(self):
        self._group().full_clean()

    def test_group_code_width_by_province(self):
        with self.assertRaises(ValidationError):
            self._group(group_code='50').full_clean()
        with self.assertRaises(ValidationError):
            self._group(group_code='5000').full_clean()
        self._group(admission_code=self.ac_js, group_code='50').full_clean()
        with self.assertRaises(ValidationError):
            self._group(admission_code=self.ac_js, group_code='500').full_clean()

    def test_subjects_required(self):
        with self.assertRaises(ValidationError):
            self._group(subject_requirement='').full_clean()
        with self.assertRaises(ValidationError):
            self._group(subject_requirement='化学,物理').full_clean()

    def test_subjects_normalized(self):
        group = self._group(subject_requirement='生物、化学')
        group.full_clean()
        self.assertEqual(group.subject_requirement, '化学,生物')

    def test_candidate_type_required(self):
        with self.assertRaises(ValidationError):
            self._group(candidate_type='').full_clean()

    def test_only_gk_benke(self):
        with self.assertRaises(ValidationError):
            self._group(admission_code=self.ac_zk).full_clean()
