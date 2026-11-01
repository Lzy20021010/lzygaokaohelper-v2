# -*- coding: utf-8 -*-
"""API-R4：“不适用”参数键不落库 + --prune-only 清理（T1–T5）。

T3/T4 会写库：两者都在用例末尾清理自造记录，tearDown 再断言计数回到基线
（Django TestCase 的事务回滚发生在 tearDown 之后，故不能只依赖回滚）。
"""
from io import StringIO

from django.core.management import call_command
from django.test import TestCase

from ai_analysis.services.ExamParamCalculator import ExamParamCalculator
from workflow.models import ExamYearParam

# GK 下不适用的三个 VE 专用键
GK_VE_KEYS = ['ve_pub_avg_score', 've_pub_low_score', 've_priv_low_score']
# VE 下不适用的七键 + 两个换算系数键
VE_GK_KEYS = [
    'total_candidates', 'benke_line_score', 'benke_line_rank', 'benke_plan_delta',
    'fj_pu_plan', 'jc_plan_total', 'jc_plan_delta', 'k_conversion', 'k_pop',
]


class ExamParamNotNeededTest(TestCase):

    def setUp(self):
        self.count0 = ExamYearParam.objects.count()

    def tearDown(self):
        # 不得污染存量：自造记录均已清理，计数回到基线
        self.assertEqual(ExamYearParam.objects.count(), self.count0)

    def test_gk_ve_keys_not_needed(self):
        """T1 GK 组合下三个 ve_* 键 status == not_needed（键不存在也算通过）。"""
        params = ExamParamCalculator.derive('GK', 'WL', 2026)['params']
        bad = {k: (params[k].get('status') if k in params else None)
               for k in GK_VE_KEYS
               if k in params and params[k].get('status') != 'not_needed'}
        self.assertEqual(bad, {})

    def test_ve_gk_keys_not_needed(self):
        """T2 VE 组合下 7 个 GK 口径键 + k_conversion/k_pop 全部 not_needed。"""
        params = ExamParamCalculator.derive('VE', 'GS', 2025)['params']
        bad = {k: params.get(k, {}).get('status')
               for k in VE_GK_KEYS
               if params.get(k, {}).get('status') != 'not_needed'}
        self.assertEqual(bad, {})

    def test_prune_removes_na_rows(self):
        """T3 --prune-only 删掉 GK/WL 下三个 ve_* 存量行（造 3 条 → 删成 0）。"""
        for key in GK_VE_KEYS:
            ExamYearParam.objects.update_or_create(
                exam_type='GK', candidate_type='WL', admission_year=2026, param_key=key,
                defaults={'status': ExamYearParam.STATUS_NEEDS_MARK, 'suggested_value': None})
        self.assertEqual(
            ExamYearParam.objects.filter(exam_type='GK', candidate_type='WL',
                                         param_key__startswith='ve_').count(), 3)

        call_command('derive_exam_params', '--prune-only',
                     '--exam-type', 'GK', '--candidate-type', 'WL', stdout=StringIO())

        self.assertEqual(
            ExamYearParam.objects.filter(exam_type='GK', candidate_type='WL',
                                         param_key__startswith='ve_').count(), 0)

    def test_prune_keeps_reviewed(self):
        """T4 已审定（reviewed）记录不被删除；同键的 needs_mark 行照删。"""
        ExamYearParam.objects.update_or_create(
            exam_type='GK', candidate_type='WL', admission_year=2026,
            param_key='ve_pub_low_score',
            defaults={'status': ExamYearParam.STATUS_REVIEWED})
        ExamYearParam.objects.update_or_create(
            exam_type='GK', candidate_type='WL', admission_year=2026,
            param_key='ve_pub_avg_score',
            defaults={'status': ExamYearParam.STATUS_NEEDS_MARK})

        call_command('derive_exam_params', '--prune-only',
                     '--exam-type', 'GK', '--candidate-type', 'WL', stdout=StringIO())

        self.assertTrue(
            ExamYearParam.objects.filter(exam_type='GK', candidate_type='WL',
                                         admission_year=2026, param_key='ve_pub_low_score',
                                         status=ExamYearParam.STATUS_REVIEWED).exists())
        self.assertFalse(
            ExamYearParam.objects.filter(exam_type='GK', candidate_type='WL',
                                         admission_year=2026,
                                         param_key='ve_pub_avg_score').exists())
        # 清理自造的 reviewed 行，保证 tearDown 计数回到基线
        ExamYearParam.objects.filter(
            exam_type='GK', candidate_type='WL', admission_year=2026,
            param_key='ve_pub_low_score').delete()

    def test_missing_not_polluted(self):
        """T5 不适用键不进 missing（missing 只表示该算没算出来）。"""
        gk = ExamParamCalculator.derive('GK', 'WL', 2026)
        ve = ExamParamCalculator.derive('VE', 'GS', 2025)
        self.assertEqual([k for k in GK_VE_KEYS if k in gk['missing']], [])
        self.assertEqual([k for k in VE_GK_KEYS if k in ve['missing']], [])
