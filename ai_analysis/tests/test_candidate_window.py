# -*- coding: utf-8 -*-
"""M4-3-OC-1 单测：候选窗口分数带预筛（词 §七-4 五判据全覆盖）。

只连测试库（TestCase 事务回滚，🔴 零生产写库）、不触网、不调 LLM。
"""
import copy

from django.conf import settings
from django.test import TestCase

from ai_analysis.services.PlanGenerator import HungarianPlanGenerator
from core_data.models import (AdmissionCode, AdmissionData, AdmissionMajorCode,
                              MajorCatalog, University)
from workflow.models import Student

_SEQ = [0]


def _uid():
    _SEQ[0] += 1
    return _SEQ[0]


def _mk_student(score='400', exam_type='GK', year=2099, ct='WL'):
    """未保存内存实例（模型字段全 CharField 语义按生产传法对齐）。"""
    return Student(id=999001, name='', gender='M', exam_province='FJ',
                   admission_year=year, exam_type=exam_type, candidate_type=ct,
                   optional_subjects='', score=score,
                   rank='1000' if exam_type == 'GK' else '', origin_area='')


class WindowFixtureMixin:
    def setUp(self):
        self.gen = HungarianPlanGenerator()
        cw = settings.AI_ANALYSIS_CONFIG['candidate_window']
        self._cw_backup = copy.deepcopy(cw)
        self.cw = cw
        self.addCleanup(self._restore_cw)
        self.majors = []          # [(AdmissionMajorCode, lowest_str_or_None)]

    def _restore_cw(self):
        settings.AI_ANALYSIS_CONFIG['candidate_window'] = self._cw_backup

    def set_window(self, **over):
        self.cw.update(over)

    def add_major(self, lowest, year=2099, exam_type='GK', ct='WL'):
        u = _uid()
        uni = University.objects.create(
            school_code='%05d' % u, name='测试学院%04d' % u, school_nature='1',
            education_level='1', governing_body='福建省', region='福建',
            city='福州市', region_type='1', city_type='1')
        code = AdmissionCode.objects.create(
            admission_year=year, exam_type=exam_type, university=uni,
            project_code='%04d' % u, project_name='测试项目%04d' % u)
        mc = MajorCatalog.objects.create(
            major_code='%07d' % u, major_name='测试专业%04d' % u,
            major_category='测试大类', sub_category='测试小类')
        amc = AdmissionMajorCode.objects.create(
            admission_code=code, candidate_type=ct, major_code='%03d' % (u % 1000),
            major=mc, major_direction='', target_region='')
        AdmissionData.objects.create(
            admission_major=amc, planned_enrollment='10',
            lowest_score=lowest if lowest is not None else '',
            highest_score='', average_score='', admission_rank='',
            tuition_fee='', remarks='')
        self.majors.append((amc, lowest))
        return amc


class TestSoftEquivalence(WindowFixtureMixin, TestCase):
    """判据①：soft（带内优先＋|Δ| 兜底）≡ 全池按 |Δ| 升序取前 limit（VERIFY-45）。"""

    def test_soft_equals_pure_delta_sort_including_tiebreak(self):
        # Δ = 0, +5, -5, +20, -40, +100（考生 400）＋ 一个无分（None 落库为 ''）
        a = self.add_major('400')     # Δ=0
        b = self.add_major('395')     # Δ=+5
        c = self.add_major('405')     # Δ=-5
        d = self.add_major('380')     # Δ=+20
        e = self.add_major('440')     # Δ=-40
        f = self.add_major('300')     # Δ=+100
        self.add_major(None)          # 无分 ⇒ 必须垫底
        self.set_window(mode='soft', band_by_risk={'balanced': 1},
                        limit_by_exam={'GK': 3, 'VE': 2})
        result = self.gen._get_candidate_majors(_mk_student(), {}, risk_preference='balanced')
        got = [m.id for m in result]
        # |Δ| 升序：0 < 5(=5 按 id 消歧：b 先于 c) < 20 ⇒ 期望 a,b,c
        self.assertEqual(got, [a.id, b.id, c.id])
        # 等价性双保险：N 改成 60 结果不变（soft 下 N 不影响窗口内容）
        self.set_window(mode='soft', band_by_risk={'balanced': 60})
        got2 = [m.id for m in self.gen._get_candidate_majors(_mk_student(), {}, risk_preference='balanced')][:3]
        self.assertEqual(got2, got)


class TestHardMode(WindowFixtureMixin, TestCase):
    """判据②：hard 只留带内、窗口变小、不报错；N 调小窗口进一步缩小。"""

    def test_hard_band_and_shrink(self):
        a = self.add_major('400')     # Δ0
        b = self.add_major('395')     # Δ5
        c = self.add_major('405')     # Δ-5
        self.add_major('380')         # Δ20（带外）
        self.set_window(mode='hard', band_by_risk={'balanced': 5},
                        limit_by_exam={'GK': 500, 'VE': 200})
        got = {m.id for m in self.gen._get_candidate_majors(_mk_student(), {}, risk_preference='balanced')}
        self.assertEqual(got, {a.id, b.id, c.id})
        self.set_window(mode='hard', band_by_risk={'balanced': 0})
        got2 = {m.id for m in self.gen._get_candidate_majors(_mk_student(), {}, risk_preference='balanced')}
        self.assertEqual(got2, {a.id})                    # N=0 只剩 Δ=0，不报错

    def test_hard_empty_band_returns_empty_no_raise(self):
        self.add_major('300')                             # Δ=100 全带外
        self.set_window(mode='hard', band_by_risk={'balanced': 1})
        result = self.gen._get_candidate_majors(_mk_student(), {}, risk_preference='balanced')
        self.assertEqual(list(result), [])                # 窗口可空——不报错（正常现象）


class TestUnscoredTail(WindowFixtureMixin, TestCase):
    """判据③：无分 major（NULL/空串/非数字/≤0）一律排窗口尾或窗口外（红线 2）。"""

    def test_unscored_after_scored_and_dropped_by_limit(self):
        s1 = self.add_major('300')    # Δ100
        s2 = self.add_major('290')    # Δ110
        s3 = self.add_major('280')    # Δ120
        x1 = self.add_major('')       # 空串
        self.add_major('abc')         # 非数字
        self.add_major('0')           # ≤0
        x2 = self.add_major(None)     # NULL
        self.set_window(mode='soft', band_by_risk={'balanced': 5},
                        limit_by_exam={'GK': 4, 'VE': 2})
        got = [m.id for m in self.gen._get_candidate_majors(_mk_student(), {}, risk_preference='balanced')]
        self.assertEqual(got[:3], [s1.id, s2.id, s3.id])   # 有分者在前（|Δ| 升序）
        self.assertIn(got[3], {x1.id, x2.id})              # 第 4 席给无分者（(inf,id) 序：x1 先）
        self.assertEqual(got[3], x1.id)                    # 确定性：inf 内按 id 消歧
        self.assertNotIn(x2.id, got[:3])                   # 无分绝不抢占前排


class TestRiskFallback(WindowFixtureMixin, TestCase):
    """判据④：risk=None/未知档 ⇒ 走 default_risk；已知档各自生效。"""

    def test_none_uses_default_band(self):
        a = self.add_major('400')
        b = self.add_major('395')
        self.add_major('380')                              # Δ20：balanced(5) 带外、aggressive(50) 带内
        self.set_window(mode='hard', band_by_risk={'balanced': 5, 'aggressive': 50},
                        default_risk='balanced',
                        limit_by_exam={'GK': 500, 'VE': 200})
        g_none = {m.id for m in self.gen._get_candidate_majors(_mk_student(), {}, risk_preference=None)}
        g_bal = {m.id for m in self.gen._get_candidate_majors(_mk_student(), {}, risk_preference='balanced')}
        g_agg = {m.id for m in self.gen._get_candidate_majors(_mk_student(), {}, risk_preference='aggressive')}
        self.assertEqual(g_none, g_bal)                    # None ⇒ default_risk
        self.assertEqual(g_bal, {a.id, b.id})
        self.assertEqual(len(g_agg), 3)                    # aggressive 带更大


class TestCacheKeyFingerprint(WindowFixtureMixin, TestCase):
    """判据⑤：缓存键含窗口指纹——同输入不同 mode / 不同生效档 ⇒ 不同键；关闭 ⇒ legacy。"""

    def test_signature_and_key_differ(self):
        ta = settings.AI_ANALYSIS_CONFIG.setdefault('tier_anchor', {})
        self.addCleanup(ta.update, {'enabled': True})
        ta['enabled'] = False      # M4-3-OC-2：尾部还有 tier 段 ⇒ 本用例只验 mode/N/limit 维度
        self.set_window(mode='soft', band_by_risk={'balanced': 30, 'aggressive': 40},
                        limit_by_exam={'GK': 500, 'VE': 200})   # M4-3-OC-3：钉住容量，只验 mode/N 维度
        sig_soft_bal = self.gen._candidate_window_signature('balanced')
        sig_soft_agg = self.gen._candidate_window_signature('aggressive')
        sig_none = self.gen._candidate_window_signature(None)
        # 词 §3.4 原式：band_by_risk.get(risk, default_risk) ⇒ 已知档返回 N 数值，
        # 未知/None 返回 default_risk 档名。两类取值必不相撞（数值 vs 档名）。
        # M4-GAP-1 后指纹尾部追加口径段（:gapeq/:gapraw）；此处开关取默认 'eq'
        self.assertEqual(sig_soft_bal, 'soft:30:L500/200:gapeq:tieroff')
        self.assertEqual(sig_soft_agg, 'soft:40:L500/200:gapeq:tieroff')
        self.assertEqual(sig_none, 'soft:balanced:L500/200:gapeq:tieroff')   # None 落 default_risk 名
        self.assertNotEqual(sig_soft_bal, sig_soft_agg)
        self.set_window(mode='hard')
        self.assertNotEqual(self.gen._candidate_window_signature('balanced'), sig_soft_bal)
        k1 = self.gen._generate_cache_key(7, 'balanced')
        self.set_window(mode='soft')
        k1b = self.gen._generate_cache_key(7, 'balanced')
        self.assertNotEqual(k1, k1b)                       # 仅 mode 变 ⇒ 键必须变
        self.set_window(enabled=False)
        self.assertEqual(self.gen._candidate_window_signature('balanced'), 'legacy')
        self.assertNotEqual(self.gen._generate_cache_key(7, 'balanced'), k1b)
        # 参考键同样带指纹（default_risk）
        self.set_window(mode='soft', enabled=True)
        kr = self.gen._generate_reference_cache_key(7)
        self.set_window(mode='hard')
        self.assertNotEqual(kr, self.gen._generate_reference_cache_key(7))


    def test_signature_includes_limit(self):
        ta = settings.AI_ANALYSIS_CONFIG.setdefault('tier_anchor', {})
        self.addCleanup(ta.update, {'enabled': True})
        ta['enabled'] = False      # M4-3-OC-2：尾部还有 tier 段 ⇒ 本用例只验 mode/N/limit 维度
        """M4-3-OC-3 §5.1 判据：`limit` 必须进指纹——只改配置不进键＝命中旧缓存＝等于没改。

        词 §3.2 的失败模式：改 `limit_by_exam` 而指纹不变 ⇒ 缓存键不变 ⇒ 7200s 内返回旧窗口，
        而且能正常跑完、看起来像通过。这条用例就是把这个「假通过」堵死。
        """
        lim = settings.AI_ANALYSIS_CONFIG['candidate_window'].get('limit_by_exam') or {}
        self.assertEqual(lim.get('GK'), 3400)      # 词 §二 决策 A 方案（GK 3400 无余量）
        self.assertEqual(lim.get('VE'), 1300)
        self.set_window(mode='soft', band_by_risk={'balanced': 30},
                        limit_by_exam={'GK': 3400, 'VE': 1300})
        sig_after = self.gen._candidate_window_signature('balanced')
        self.assertEqual(sig_after, 'soft:30:L3400/1300:gapeq:tieroff')   # GAP-1 口径段在末尾追加
        self.assertNotEqual(sig_after, 'soft:30')  # 新旧指纹必然不同 ⇒ 存量缓存自然失效
        # 词 §5.1 字面口径：参考数据键走 risk=None ⇒ 同样必须带容量段
        self.assertEqual(self.gen._candidate_window_signature(None),
                         'soft:balanced:L3400/1300:gapeq:tieroff')
        k_after = self.gen._generate_cache_key(7, 'balanced')
        self.set_window(limit_by_exam={'GK': 500, 'VE': 200})
        self.assertEqual(self.gen._candidate_window_signature('balanced'), 'soft:30:L500/200:gapeq:tieroff')
        self.assertNotEqual(k_after, self.gen._generate_cache_key(7, 'balanced'))
        self.set_window(enabled=False)             # legacy 分支性质不变（开关仍可回退）
        self.assertEqual(self.gen._candidate_window_signature('balanced'), 'legacy')


class TestDisabledFallback(WindowFixtureMixin, TestCase):
    """开关回退：enabled=False ⇒ 旧行为（截断，不预筛不报错）。"""

    def test_disabled_legacy(self):
        for low in ('400', '395', '380', '370', '360'):
            self.add_major(low)
        self.set_window(enabled=False, limit_by_exam={'GK': 3, 'VE': 2})
        result = self.gen._get_candidate_majors(_mk_student(), {}, risk_preference='balanced')
        self.assertEqual(len(result), 3)
