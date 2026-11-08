# -*- coding: utf-8 -*-
"""UAT-I：依赖参数审定 → 下游 k 键联动重算（审定值注入 derive）。

T1 联动生效：2025 GK/WL total_candidates 审定值 X ≠ 源表 T(2025) ⇒ 2026 组合的
   k_plan_benke / k_plan_zhuanke / k_conversion 三键 suggested_value 必须等于「以 X 为
   t_to」的重算值，且与源表口径算出的值不同（先自证两值有差，确保用例有区分力）。
T2 审定保护：2026 GK/WL k_conversion 预置 reviewed ⇒ 联动后审定侧（reviewed_value /
   status / effective_value）逐字不动，且审定接口响应不受联动失败影响。

⚠️ 与词的一处**事实性偏离**（留痕，待 Lzy 裁定）：
词 T2 写「断言其 suggested_value/reviewed_value 均不变」，但 derive 落库命令早于本笔
既有 M-4 语义（`derive_exam_params.py:145-152`；`ExamYearParam.suggested_value` 字段注释
「建议值（9a 算出，每次重算覆盖）」）＝**审定侧逐字不动、算值侧照常刷新**。
故 T2 断言：reviewed_value / status / effective_value 不变（审定优先），suggested_value
按 M-4 刷新为联动重算值（据此同时证明联动确实执行、且只动算值侧）。
若 Lzy 要求连 suggested_value 一并冻结，需另笔改 derive 命令层语义，不在本笔三落点内。

造数据全部 _TMP 前缀/备注，TestCase 事务回滚；不点真实 LLM、不写生产库。
"""
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.test import APIClient

from ai_analysis.services.ExamParamCalculator import ExamParamCalculator
from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
from core_data.models import (AdmissionCode, AdmissionData, AdmissionMajorCode,
                              MajorCatalog, ScoreRankTable, University)
from workflow.models import ExamYearParam

User = get_user_model()

EXAM, CT = 'GK', 'WL'
T_SRC_2025 = 192096            # 源表 T(2025)（与 test_rank_conversion 生产库锚点同源）
BENKE_2025, BENKE_2026 = 119155, 120000
T_2026 = 200000
JC_2025, JC_2026 = 59360, 60000
X_DEP = 150000                 # 审定注入值（≠ 源表 T(2025)，两值必须有差）
DELTA = (BENKE_2026 - BENKE_2025) + (JC_2026 - JC_2025)      # 845 + 640 = 1485


def _k_source():
    """源表口径（不注入审定值）：k = Δ / T(2025)。"""
    return round(DELTA / float(T_SRC_2025), 6)


def _k_dep():
    """审定注入口径：k = Δ / X（X 来自 ExamYearParam.reviewed_value）。"""
    return round(DELTA / float(X_DEP), 6)


class UatIDepLinkageTest(TestCase):

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        rows = [
            (2025, 215, T_SRC_2025, ''), (2025, 441, BENKE_2025, 'benke'), (2025, 688, 58, ''),
            (2026, 220, T_2026, ''), (2026, 445, BENKE_2026, 'benke'), (2026, 690, 55, ''),
        ]
        ScoreRankTable.objects.bulk_create([
            ScoreRankTable(province='福建', exam_type=EXAM, candidate_type=CT,
                           admission_year=y, score=s, count=None, cumulative=c,
                           source='official', remark='_TMP_UAT-I 联动测试种子', batch_line=bl)
            for (y, s, c, bl) in rows
        ])

        major = MajorCatalog.objects.create(major_code='980002', major_name='_TMP 联动测试专业',
                                            major_category='_TMP 测试大类', sub_category='_TMP 测试小类')
        uni = University.objects.create(school_code='98002', name='_TMP 联动测试高职学院',
                                        school_nature='PU', education_level='JC',
                                        governing_body='福建省', region='福建', city='福州市',
                                        region_type='1', city_type='1')
        for i, (year, total) in enumerate(sorted({2025: JC_2025, 2026: JC_2026}.items()), start=1):
            code = AdmissionCode.objects.create(admission_year=year, exam_type=EXAM, university=uni,
                                                project_code='%04d' % (9900 + i),
                                                project_name='_TMP 联动测试项目%d' % year)
            am = AdmissionMajorCode.objects.create(admission_code=code, candidate_type=CT,
                                                   major_code='980', major=major)
            AdmissionData.objects.create(admission_major=am, planned_enrollment=total,
                                         lowest_score='', highest_score='', average_score='',
                                         admission_rank='', tuition_fee='')

        cls.sa = (User.objects.filter(role='SA').first()
                  or User.objects.create_user(username='_TMP_uat_i_sa', password='x', role='SA'))

    def setUp(self):
        ScoreRankConverter.clear_cache()
        self.addCleanup(ScoreRankConverter.clear_cache)
        self.client = APIClient()
        self.client.force_authenticate(user=self.sa)

    # ---------- helpers ----------
    def _review(self, pk, value, note='_TMP 联动测试审定理由'):
        return self.client.post('/workflow/api/exam-params/%d/review/' % pk,
                                {'value': value, 'note': note}, format='json')

    def _dep_row(self):
        """2025 GK/WL total_candidates 待审定行（值＝源表 max_cum，模拟 derive 落库）。"""
        return ExamYearParam.objects.create(
            exam_type=EXAM, candidate_type=CT, admission_year=2025,
            param_key='total_candidates', status=ExamYearParam.STATUS_NEEDS_MARK,
            suggested_value=T_SRC_2025, source='_TMP 源表 max_cum',
            formula='max_cum（ScoreRankConverter._total）')

    def _row_2026(self, key):
        return ExamYearParam.objects.get(exam_type=EXAM, candidate_type=CT,
                                         admission_year=2026, param_key=key)

    # ---------- T1：联动生效 ----------
    def test_t1_dep_review_refreshes_downstream_k(self):
        # 0) 自证：源表口径 vs 审定注入口径，两值必须有差（否则用例无区分力）
        base = ExamParamCalculator.derive(EXAM, CT, 2026)
        self.assertEqual(base['params']['k_conversion']['value'], _k_source())
        self.assertNotEqual(_k_source(), _k_dep())

        # 1) 造 2025 total_candidates 待审定行 → 走真实审定接口（联动在视图内触发）
        dep = self._dep_row()
        resp = self._review(dep.pk, X_DEP)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['reviewed_value'], X_DEP)

        # 2) 2026 组合三个下游 k 键 ⇒ 全部按 X 重算（与源表口径值不同）
        expect = {
            'k_plan_benke': round((BENKE_2026 - BENKE_2025) / float(X_DEP), 6),
            'k_plan_zhuanke': round((JC_2026 - JC_2025) / float(X_DEP), 6),
            'k_conversion': _k_dep(),
        }
        src = {
            'k_plan_benke': round((BENKE_2026 - BENKE_2025) / float(T_SRC_2025), 6),
            'k_plan_zhuanke': round((JC_2026 - JC_2025) / float(T_SRC_2025), 6),
            'k_conversion': _k_source(),
        }
        for key, val in expect.items():
            row = self._row_2026(key)
            self.assertEqual(row.suggested_value, val, key)
            self.assertNotEqual(row.suggested_value, src[key], key)

        # 3) k_pop 维持 21:46 裁定「建议值固定 0」，不随依赖联动
        self.assertEqual(self._row_2026('k_pop').suggested_value, 0.0)

    # ---------- T2：审定保护 ----------
    def test_t2_reviewed_k_conversion_protected(self):
        V = 0.123456
        ExamYearParam.objects.create(
            exam_type=EXAM, candidate_type=CT, admission_year=2026, param_key='k_conversion',
            status=ExamYearParam.STATUS_REVIEWED, reviewed_value=V, suggested_value=0.05,
            reviewed_by=self.sa)

        dep = self._dep_row()
        resp = self._review(dep.pk, X_DEP)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.data['reviewed_value'], X_DEP)

        row = self._row_2026('k_conversion')
        self.assertEqual(row.status, ExamYearParam.STATUS_REVIEWED)
        self.assertEqual(row.reviewed_value, V)          # 审定侧逐字不动
        self.assertEqual(row.effective_value, V)         # 生效值仍取审定值（审定优先）
        # M-4：算值侧照常刷新 ⇒ 联动确实执行，且只动算值侧
        self.assertEqual(row.suggested_value, _k_dep())

        # 联动失败（derive 抛错）⇒ 仅记日志，审定响应仍 200 且审定值已落
        with mock.patch('django.core.management.call_command',
                        side_effect=RuntimeError('_TMP 联动失败注入')):
            resp2 = self._review(dep.pk, X_DEP + 1, note='_TMP 联动失败分支')
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2.data['reviewed_value'], X_DEP + 1)
