# -*- coding: utf-8 -*-
"""W24 导入点验：中文字段（院校名/考试类型/考生类别/专业名）→ id 或缩略名。"""
from django.test import TestCase

from core_data.models import (University, AdmissionCode, AdmissionMajorGroup, MajorCatalog)
from core_data.resources.AdmissionMajorCodeResource import AdmissionMajorCodeResource
from core_data.models.AdmissionMajorGroupModel import subject_display


class ImportChineseConversionTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.uni = University.objects.create(
            school_code='10201', name='点验大学', governing_body='教育部', region='福建', city='福州')
        cls.ac_fj = AdmissionCode.objects.create(
            admission_year=2025, exam_type='GK', university=cls.uni, project_code='0001',
            project_name='点验项目', province='FJ', batch='BK')
        cls.ac_ve = AdmissionCode.objects.create(
            admission_year=2026, exam_type='VE', university=cls.uni, project_code='0002',
            project_name='点验VE项目', province='FJ', batch='ZK')
        cls.group = AdmissionMajorGroup.objects.create(
            admission_code=cls.ac_fj, candidate_type='WL', group_code='500', subject_requirement='CH,BI')
        cls.major = MajorCatalog.objects.create(
            major_code='020101', major_name='点验本科专业', education_level='OG')

    def _gk_row(self, **over):
        row = {
            '招生年份': 2025,
            '考试类型': '普通高考',
            '招生项目代码': '0001',
            '招生项目名称': '点验项目',
            '招生院校': '点验大学',
            '招生省份': '福建',
            '招生批次': '本科批',
            '考生类别': '物理组',
            '招生专业代码': '001',
            '招生专业名称': '',
            '专业组代号': '500',
        }
        row.update(over)
        return row

    def _ve_row(self, **over):
        row = {
            '招生年份': 2026,
            '考试类型': '高职分类考试',
            '招生项目代码': '0002',
            '招生项目名称': '点验VE项目',
            '招生院校': '点验大学',
            '招生省份': '福建',
            '招生批次': '专科批',
            '考生类别': '面向高中生类',
            '招生专业代码': '05',
            '招生专业名称': '',
            '专业组代号': '',
        }
        row.update(over)
        return row

    def test_university_name_resolved_to_id(self):
        res = AdmissionMajorCodeResource()
        row = self._gk_row(**{
            '招生院校': '点验大学', '考试类型': '普通高考', '招生批次': '本科批',
            '招生省份': '福建', '招生专业代码': '001', '专业组代号': '500',
            '考生类别': '物理组',
        })
        res.before_import_row(row)
        self.assertEqual(row['admission_code'], self.ac_fj.pk)
        self.assertEqual(row['major_group'], self.group.pk)

    def test_exam_type_chinese_to_code(self):
        res = AdmissionMajorCodeResource()
        row = self._gk_row()
        res.before_import_row(row)
        self.assertEqual(row['考试类型'], 'GK')
        row = self._ve_row(**{
            '招生项目代码': '0002', '招生项目名称': '点验VE项目',
            '招生批次': '专科批', '专业组代号': '',
        })
        res.before_import_row(row)
        self.assertEqual(row['考试类型'], 'VE')

    def test_candidate_type_chinese_to_short(self):
        res = AdmissionMajorCodeResource()
        row = self._gk_row(**{'考生类别': '物理组'})
        res.before_import_row(row)
        self.assertEqual(row['candidate_type'], 'WL')
        row = self._ve_row(**{'考生类别': '面向高中生类'})
        res.before_import_row(row)
        self.assertEqual(row['candidate_type'], 'GS')

    def test_major_name_chinese_to_id(self):
        res = AdmissionMajorCodeResource()
        row = self._gk_row(**{'招生专业名称': '点验本科专业'})
        res.before_import_row(row)
        self.assertEqual(row['major'], self.major.pk)

    def test_group_code_autofilled_subject_is_short(self):
        self.assertEqual(self.group.subject_requirement, 'CH,BI')
        self.assertEqual(subject_display(self.group.subject_requirement), '化学、生物')

    def test_import_order_group_before_major_code(self):
        f = list(AdmissionMajorCodeResource.Meta.fields)
        self.assertLess(f.index('group_code'), f.index('major_code'))
        self.assertEqual(len(f), 13)
