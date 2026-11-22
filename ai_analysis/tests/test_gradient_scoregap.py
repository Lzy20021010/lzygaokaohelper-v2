"""
M3-8 等效分分差内核测试（GradientCalculator / predict 入口 / BC-3 参数注入）。
使用合成一分一段表种子（score_rank_seed），与官方数据无关，仅验证内核连通与规则正确。
"""
from unittest.mock import MagicMock, patch

from django.test import override_settings
from django.test import TestCase

from core_data.models import (University, MajorCatalog, AdmissionCode,
                              AdmissionMajorCode, AdmissionData)
from ai_analysis.services.GradientPredictor import GradientPredictor
from ai_analysis.services.GradientCalculator import GradientCalculator, GradientParamsError
from .score_rank_seed import seed_score_rank_table


class GradientScoreGapTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        seed_score_rank_table()
        cls.uni = University.objects.create(
            school_code='12345', name='测试学院甲', school_nature='PU', education_level='JC',
            governing_body='省教育厅', region='福建', city='福州', region_type='EA')
        cls.uni2 = University.objects.create(
            school_code='12346', name='测试学院乙', school_nature='PU', education_level='JC',
            governing_body='省教育厅', region='福建', city='泉州', region_type='EA')
        cls.maj = MajorCatalog.objects.create(major_code='030101', major_name='动物医学',
                                              major_category='农林牧渔大类', sub_category='畜牧业类')
        cls.maj2 = MajorCatalog.objects.create(major_code='030102', major_name='宠物医疗',
                                               major_category='农林牧渔大类', sub_category='畜牧业类')
        cls.codes, cls.majors = {}, {}
        for y in (2023, 2024, 2025):
            c = AdmissionCode.objects.create(admission_year=y, exam_type='GK', university=cls.uni,
                                             project_code='1001', project_name='测试学院甲')
            cls.codes[y] = c
            cls.majors[y] = AdmissionMajorCode.objects.create(
                admission_code=c, candidate_type='WL', major_code='010', major=cls.maj)
        # 历史最低分：2024=500，2023=480；当年 2025 行
        AdmissionData.objects.create(admission_major=cls.majors[2025], planned_enrollment='10',
                                     highest_score='610', average_score='', lowest_score='600',
                                     admission_rank='45000', tuition_fee='6000')
        AdmissionData.objects.create(admission_major=cls.majors[2024], planned_enrollment='10',
                                     highest_score='', average_score='505', lowest_score='500',
                                     admission_rank='60000', tuition_fee='6000')
        AdmissionData.objects.create(admission_major=cls.majors[2023], planned_enrollment='12',
                                     highest_score='', average_score='', lowest_score='480',
                                     admission_rank='65000', tuition_fee='6000')
        # 无历史的新专业（同类参照用）
        cls.fresh_major = AdmissionMajorCode.objects.create(
            admission_code=cls.codes[2025], candidate_type='WL', major_code='011', major=cls.maj2)
        AdmissionData.objects.create(admission_major=cls.fresh_major, planned_enrollment='8',
                                     lowest_score='590', admission_rank='46000', tuition_fee='5000')
        # 同地区同类院校参照数据（另一院校 2024/2023 有最低分）
        c24 = AdmissionCode.objects.create(admission_year=2024, exam_type='GK', university=cls.uni2,
                                           project_code='1002', project_name='测试学院乙')
        m24 = AdmissionMajorCode.objects.create(admission_code=c24, candidate_type='WL',
                                                major_code='012', major=cls.maj)
        AdmissionData.objects.create(admission_major=m24, planned_enrollment='9',
                                     lowest_score='500', admission_rank='70000', tuition_fee='6000')
        # VE 专业
        cve = AdmissionCode.objects.create(admission_year=2025, exam_type='VE', university=cls.uni,
                                           project_code='2001', project_name='测试学院甲(高职分类)')
        cls.ve_major = AdmissionMajorCode.objects.create(admission_code=cve, candidate_type='GS',
                                                         major_code='20', major=cls.maj)
        AdmissionData.objects.create(admission_major=cls.ve_major, planned_enrollment='20',
                                     highest_score='650', lowest_score='640', tuition_fee='6000')
        cls.entry = GradientPredictor()

    # ---------- 内核主链路 ----------

    def test_gk_safe_with_snapshot(self):
        r = self.entry.predict(admission_major=self.majors[2025], year=2025, rank='30000')
        self.assertEqual(r['method'], 'score_gap')
        self.assertEqual(r['gradient'], 'safe')            # eq(2024)=630 -> gap 130/150
        self.assertEqual(r['gradient_label'], '保底')
        sg = r['score_gap']
        self.assertEqual(sg['param_source'], 'settings')
        self.assertEqual(sg['lookback_years_used'], 3)
        self.assertEqual(sg['n_used'], 2)                 # 2025 不在回看内；2024/2023
        self.assertEqual(sg['gaps'][2024], 130.0)
        self.assertEqual(sg['reference'], 'direct')
        # 🔴 M4-3-OC-2 §4.7：band_soft_bounds 的 'safe': 30 绝对线已删——保底下界变成逐考生
        #    DeltaSafeMin（≈65–111）后，绝对线会让所有 safe 项无脑告警。保底过深改由
        #    tier_anchor.safe_over 相对线在 PlanGenerator 侧判定（regraded.safe_deep_flagged，
        #    由 test_tier_anchor 覆盖）。🔴 只改告警线、不改归档；rush 侧绝对线仍在（他例覆盖）。
        self.assertIsNone(sg['band_over'])

    def test_gk_rush(self):
        r = self.entry.predict(admission_major=self.majors[2025], year=2025, rank='120000')
        self.assertEqual(r['gradient'], 'rush')
        self.assertLess(r['score_gap']['gap_rep'], -5)
        self.assertIsNotNone(r['score_gap']['band_over'])  # 低于 -20 软下界

    def test_score_only_converts_rank(self):
        r = self.entry.predict(admission_major=self.majors[2025], year=2025, score='600')
        self.assertEqual(r['method'], 'score_gap')
        # 种子公式 cumulative=(750-s)*250+1000：600 分 -> 38500
        self.assertEqual(r['score_gap']['student_rank'], 38500)

    def test_redline_keys_present(self):
        r = self.entry.predict(admission_major=self.majors[2025], year=2025, rank='30000')
        for k in ('gradient', 'confidence', 'scenario', 'model_version',
                  'hist_years_used', 'rank_anchors', 'gradient_label'):
            self.assertIn(k, r)

    def test_determinism(self):
        a = self.entry.predict(admission_major=self.majors[2025], year=2025, rank='30000')
        b = self.entry.predict(admission_major=self.majors[2025], year=2025, rank='30000')
        self.assertEqual(a, b)

    def test_student_style_and_kwarg_style_agree(self):
        student = MagicMock(id=1, rank='30000', score='600', exam_province='FJ')
        r1 = self.entry.predict(student, self.majors[2025], 2025)
        r2 = self.entry.predict(score=None, rank='30000',
                                 admission_major=self.majors[2025], year=2025)
        self.assertEqual(r1['gradient'], r2['gradient'])
        self.assertEqual(r1['score_gap']['gap_rep'], r2['score_gap']['gap_rep'])

    def test_confidence_rules(self):
        r = self.entry.predict(admission_major=self.majors[2025], year=2025, rank='30000')
        self.assertEqual(r['confidence'], 0.75)  # 2 年可用

    def test_similar_reference_when_no_history(self):
        r = self.entry.predict(admission_major=self.fresh_major, year=2025, rank='30000')
        self.assertEqual(r['score_gap']['reference'], 'similar')
        # keepdb 测试库含真实福建数据，参照可用年数不固定 -> 结构性断言
        self.assertGreaterEqual(r['score_gap']['n_used'], 1)
        self.assertIn(r['gradient'], ('stable', 'safe'))  # 高职类参照线普遍低于等效分 630
        self.assertLess(r['confidence'], 0.75)            # 同类参照/跳过年已按规则下调
        self.assertTrue(any('同类院校' in b for b in r['basis']))

    def test_insufficient_no_fabrication(self):
        r = self.entry.predict(admission_major=self.majors[2025], year=2025)
        self.assertIsNone(r['gradient'])
        self.assertEqual(r['score_gap']['status'], 'insufficient_input')
        self.assertIn('display_data', r)

    # ---------- VE（BC-1/CF-1） ----------

    def test_ve_manual_no_raise(self):
        r = self.entry.predict(admission_major=self.ve_major, year=2025, score='650')
        self.assertEqual(r['method'], 'manual')
        self.assertEqual(r['grading'], 'manual')
        self.assertIsNone(r['gradient'])
        self.assertEqual(r['model_version'], 've-manual-v1')
        self.assertTrue(r['display_data'])
        # CF-1：不产生任何位次换算痕迹
        self.assertNotIn('score_gap', r)

    # ---------- BC-3 参数注入 ----------

    def test_injection_overrides_and_source(self):
        injected = {'gap_ranges': {'safe': {'min': 200}, 'stable': {'min': -5, 'max': 200}}}
        r = self.entry.predict(admission_major=self.majors[2025], year=2025,
                               rank='30000', gradient_params=injected)
        self.assertEqual(r['gradient'], 'stable')                       # 默认应为 safe
        self.assertEqual(r['score_gap']['param_source'], 'request')
        self.assertEqual(r['score_gap']['gap_ranges_used']['safe']['min'], 200)
        r_default = self.entry.predict(admission_major=self.majors[2025], year=2025, rank='30000')
        self.assertEqual(r_default['gradient'], 'safe')                 # 去入参回落 settings
        self.assertEqual(r_default['score_gap']['param_source'], 'settings')

    def test_injection_lookback_and_aggregate(self):
        r = self.entry.predict(admission_major=self.majors[2025], year=2025, rank='30000',
                               gradient_params={'lookback_years': 1, 'gap_aggregate': 'latest'})
        self.assertEqual(r['score_gap']['lookback_years_used'], 1)
        self.assertEqual(r['score_gap']['n_used'], 1)                   # 只剩 2024
        self.assertEqual(r['score_gap']['gap_rep'], 130.0)
        self.assertEqual(r['confidence'], 0.60 * 0.8 if r['score_gap']['skipped_years'] else 0.60)

    def _expect_params_error(self, params):
        with self.assertRaises(GradientParamsError):
            GradientCalculator().resolve_params(params)

    def test_invalid_params_raise_not_silent(self):
        self._expect_params_error({'gap_ranges': {'stable': {'min': 5, 'max': -5}}})          # C1
        self._expect_params_error({'gap_ranges': {'safe': {'min': 99999}}})                    # C2
        self._expect_params_error({'lookback_years': 7})                                        # C3
        self._expect_params_error({'gap_aggregate': 'median'})                                  # C3
        self._expect_params_error({'profile': 'not_exist'})                                     # C4
        self._expect_params_error({'unknown_field': 1})                                         # 未知字段

    def test_profile_reference_valid(self):
        r = self.entry.predict(admission_major=self.majors[2025], year=2025, rank='30000',
                               gradient_params={'profile': 'default'})
        self.assertEqual(r['score_gap']['param_source'], 'request')
        self.assertEqual(r['score_gap']['profile'], 'default')

    def test_settings_profile_change_takes_effect(self):
        """反向验证：改 settings profiles.default 的区间 -> 档位应改变（证明配置真生效）。"""
        cfg = self._deep_cfg()
        cfg['gradient']['profiles']['default'] = {'rush': {'max': 150}, 'stable': {'min': 150, 'max': 190}, 'safe': {'min': 190}}
        with override_settings(AI_ANALYSIS_CONFIG=cfg):
            r = GradientPredictor().predict(
                admission_major=self.majors[2025], year=2025, rank='30000')
        self.assertEqual(r['gradient'], 'rush')      # gap_rep 140 < 200

    def _deep_cfg(self):
        import copy
        from django.conf import settings
        return copy.deepcopy(settings.AI_ANALYSIS_CONFIG)
