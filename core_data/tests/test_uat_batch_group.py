# -*- coding: utf-8 -*-
"""W22 回归：招生项目省份／多批次、专业代码批次、专业组校验与导入链定位。"""
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from core_data.models import AdmissionCode, AdmissionMajorGroup, University
from core_data.resources.AdmissionMajorCodeResource import AdmissionMajorCodeResource
from core_data.resources.AdmissionMajorGroupResource import AdmissionMajorGroupResource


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
            group_code='500', subject_requirement='CH,BI')
        AdmissionMajorGroup.objects.create(
            admission_code=ac_js, candidate_type='WL',
            group_code='50', subject_requirement='CH,BI')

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
                    group_code='500', subject_requirement='CH,BI')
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

    def test_subjects_illegal_rejected(self):
        with self.assertRaises(ValidationError):
            self._group(subject_requirement='CH,ZY', group_code='123').full_clean()

    def test_subjects_normalized(self):
        group = self._group(subject_requirement='BI、CH', group_code='123')
        group.full_clean()
        self.assertEqual(group.subject_requirement, 'CH,BI')

    def test_subjects_empty_allowed(self):
        group = self._group(subject_requirement='', group_code='123')
        group.full_clean()
        self.assertEqual(group.subject_requirement, '')

    def test_subjects_one_allowed(self):
        group = self._group(subject_requirement='BI', group_code='123')
        group.full_clean()
        self.assertEqual(group.subject_requirement, 'BI')

    def test_subjects_three_rejected(self):
        with self.assertRaises(ValidationError):
            self._group(subject_requirement='CH,BI,PO', group_code='123').full_clean()

    def test_fj_group_code_auto_subjects(self):
        expected = ['CH', 'CH,BI', 'BI', 'BI,GE', 'PO', 'PO,GE', 'GE', '']
        for code, want in zip(('500', '516', '600', '619', '700', '719', '900', '999'), expected):
            group = self._group(admission_code=self.ac_bk, group_code=code, subject_requirement='')
            group.full_clean()
            self.assertEqual(group.subject_requirement, want)

    def test_js_group_code_no_auto(self):
        group = self._group(admission_code=self.ac_js, group_code='50', subject_requirement='CH')
        group.full_clean()
        self.assertEqual(group.subject_requirement, 'CH')

    def test_import_group_code_leading_zero_kept(self):
        res = AdmissionMajorGroupResource()
        row = dict(招生年份=2025, 考试类型='普通高考', 招生项目代码='0003',
                   admission_code=self.ac_js.id, 考生类别='WL', 专业组代号='1',
                   再选科目='', 专业组备注='')
        res.before_import_row(row)
        self.assertEqual(row['专业组代号'], '01')
        self.assertIsInstance(row['专业组代号'], str)

        row = dict(招生年份=2025, 考试类型='普通高考', 招生项目代码='0001',
                   admission_code=self.ac_bk.id, 考生类别='WL', 专业组代号='1',
                   再选科目='', 专业组备注='')
        res.before_import_row(row)
        self.assertEqual(row['专业组代号'], '001')
        self.assertIsInstance(row['专业组代号'], str)

    def test_import_empty_subject_and_fj_auto(self):
        res = AdmissionMajorGroupResource()
        row = dict(招生年份=2025, 考试类型='普通高考', 招生项目代码='0001',
                   admission_code=self.ac_bk.id, 考生类别='WL', 专业组代号='500',
                   再选科目='', 专业组备注='')
        res.before_import_row(row)
        self.assertEqual(row['再选科目'], 'CH')

        row = dict(招生年份=2025, 考试类型='普通高考', 招生项目代码='0003',
                   admission_code=self.ac_js.id, 考生类别='WL', 专业组代号='50',
                   再选科目='', 专业组备注='')
        res.before_import_row(row)
        self.assertEqual(row['再选科目'], '')

    def test_candidate_type_required(self):
        with self.assertRaises(ValidationError):
            self._group(candidate_type='').full_clean()

    def test_only_gk_benke(self):
        with self.assertRaises(ValidationError):
            self._group(admission_code=self.ac_zk).full_clean()
