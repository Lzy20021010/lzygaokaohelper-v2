# -*- coding: utf-8 -*-
"""M4-3-OC-2 单测：档位锚点（tier）／分位定档／反推 DeltaSafeMin／safe 位方向性／配比／序号／回退。

合成一分一段表**按年份错位**——各年同斜率的表会让 `E(t)≡score`，恰好复现本笔要治的「够保就满分」
式假象，无法用来证伪：

    cumulative(score, Y) = (700 - score) * 100 + (Y - 2020) * 800   （score 200..700，步长 5）

期望值由本文件内 `_oracle_*` 三个小函数**按词 §3.1–§3.4 的字面规则独立重算**（不读实现代码），
实现与 oracle 必须逐值相等；另对手算得清的关键数字写死断言（p40/p50、DSM、排除原因）。

🔴 测试纪律：合成数据一律写在 `setUpTestData`（Django 只对它做类级 atomic＋回滚）。写在 `setUpClass`
会永久留在 `--keepdb` 复用的测试库里，与其它模块 `ignore_conflicts` 的种子相撞 ⇒「本模块全绿、
后继模块假红」（M4-GAP-1-R5 实测踩过）。
"""
import copy
import json

from django.conf import settings
from django.test import TestCase

from ai_analysis.services.PlanGenerator import HungarianPlanGenerator
from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
from common.utils.CacheManager import CacheManager
from core_data.models import (AdmissionCode, AdmissionData, AdmissionMajorCode,
                              MajorCatalog, ScoreRankTable, University)
from workflow.models import Student

YEARS = (2023, 2024, 2025, 2026)
MAIN = (('UG', 'PU'), ('UG', 'PR'), ('JC', 'PU'), ('JC', 'PR'))

# 每池 10 条最低分（升序排列后的第 5 小即 p40：int(10*0.40)=4）
POOLS = {
    ('UG', 'PU', 2025): [500, 480, 460, 440, 420, 400, 380, 360, 340, 320],
    ('UG', 'PR', 2025): [450, 430, 410, 390, 370, 350, 330, 310, 290, 270],
    ('JC', 'PU', 2025): [420, 400, 380, 360, 340, 320, 300, 280, 260, 240],
    ('JC', 'PR', 2025): [400, 380, 360, 340, 320, 300, 280, 260, 240, 220],
}
SMALL_POOL = ('JC', 'PR', 2024)          # 5 条 < pool_min_n(30) ⇒ 专测 anchor_weak
SMALL_VALS = [390, 370, 350, 330, 310]
SF_VALS = [300]                          # 非主档：必须不进任何池
VE_VALS = [320, 310, 300]                # VE 候选池（VE 无一分一段表 ⇒ E=None ⇒ no_eq）


# ---------- oracle：照词 §3.1/§3.3/§3.4 字面规则独立实现（不读实现代码） ----------
def _oracle_p40(vals):
    s = sorted(vals)
    n = len(s)
    return s[min(n - 1, int(n * 0.40))] if n else None


def _oracle_pctile(vals, eq):
    s = [v for v in vals if v > 0]
    return (sum(1 for v in s if v <= eq) / len(s)) if s else None


def _oracle_resolve(eq, p_lo):
    """返回 (target_tier, delta_safe_min, degraded, reasons)。"""
    info = {}
    for el, nat in MAIN:
        vals = POOLS[(el, nat, 2025)]
        pct = _oracle_pctile(vals, eq)
        reason = ('pctile_1.0' if pct >= 1.0 else ('pctile_below_lo' if pct < p_lo else None))
        info['%s/%s' % (el, nat)] = (_oracle_p40(vals), pct, reason)
    A = {t: v for t, v in info.items() if v[2] is None}
    if A:
        tgt = min(A, key=lambda t: (A[t][0], t))
        deg = None
    elif all(v[2] == 'pctile_1.0' for v in info.values()):
        tgt = max(info, key=lambda t: (info[t][0], t))
        deg = 'above_pool'
    else:
        tgt = max(info, key=lambda t: (info[t][1] if info[t][1] is not None else -1, t))
        deg = 'below_p_lo'
    return tgt, round(eq - info[tgt][0], 1), deg, {t: v[2] for t, v in info.items()}


def seed_tables(candidate_types=('WL', 'GS')):
    rows = []
    for y in YEARS:
        for ct in candidate_types:
            for score in range(200, 701, 5):
                rows.append(ScoreRankTable(
                    province='福建', exam_type='GK', candidate_type=ct, admission_year=y,
                    score=score, count=100, cumulative=(700 - score) * 100 + (y - 2020) * 800,
                    source='test-seed', remark='M4-3-OC-2 等位分错位表'))
    ScoreRankConverter.clear_cache()
    ScoreRankTable.objects.bulk_create(rows, ignore_conflicts=True)


class TierFixtureMixin:
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        seed_tables(('WL', 'GS'))
        cls.maj, _ = MajorCatalog.objects.get_or_create(
            major_code='9100001',
            defaults=dict(major_name='档位测试专业', major_category='测试大类', sub_category='测试小类'))
        cls.ids = {}
        spec = dict(((k, v) for k, v in POOLS.items()))
        spec[(SMALL_POOL[0], SMALL_POOL[1], SMALL_POOL[2])] = SMALL_VALS
        spec[('JC', 'SF', 2025)] = SF_VALS            # school_nature='SF'，education_level='JC'
        for idx, ((el, nat, yr), lows) in enumerate(spec.items(), start=1):
            uni, _ = University.objects.get_or_create(
                school_code='%05d' % idx,          # 🔴 max_length=5（UniversityModel.py:11）
                defaults=dict(name='档位测试学院%s%s%d' % (el, nat, yr), school_nature=nat,
                              education_level=el, governing_body='福建省', region='福建',
                              city='福州市', region_type='1', city_type='1'))
            code, _ = AdmissionCode.objects.get_or_create(
                admission_year=yr, exam_type='GK', university=uni,
                project_code='%04d' % idx,        # 🔴 max_length=4（AdmissionCodeModel.py）
                defaults=dict(project_name='档位测试项目%d' % yr))
            for k, low in enumerate(lows):
                am = AdmissionMajorCode.objects.create(admission_code=code, candidate_type='WL',
                                                       major_code='9%02d' % k, major=cls.maj)
                AdmissionData.objects.create(admission_major=am, planned_enrollment='10',
                                             lowest_score=str(low), highest_score='', average_score='',
                                             admission_rank='', tuition_fee='')
                cls.ids.setdefault((el, nat, yr), []).append(am.id)

        # VE 候选（exam_type='VE'／candidate_type='GS'）：判据 4/6b/13 的前提
        ve_uni, _ = University.objects.get_or_create(
            school_code='90099',
            defaults=dict(name='档位测试高职学院', school_nature='PU', education_level='JC',
                          governing_body='福建省', region='福建', city='福州市', region_type='1',
                          city_type='1'))
        ve_code, _ = AdmissionCode.objects.get_or_create(
            admission_year=2025, exam_type='VE', university=ve_uni, project_code='9099',
            defaults=dict(project_name='档位测试高职项目'))
        # 🔴 M4-3-OC-5：`_anchor_year` 改为严格早于报考年 ⇒ VE 必须有「早一年」的数据，
        #    否则 y_ref=None、整个用例退化为 no_anchor_data。故补 2024 一条（不进候选窗口）。
        ve_code_prev, _ = AdmissionCode.objects.get_or_create(
            admission_year=2024, exam_type='VE', university=ve_uni, project_code='9098',
            defaults=dict(project_name='档位测试高职项目2024'))
        prev_am = AdmissionMajorCode.objects.create(admission_code=ve_code_prev,
                                                    candidate_type='GS', major_code='809',
                                                    major=cls.maj)
        AdmissionData.objects.create(admission_major=prev_am, planned_enrollment='10',
                                     lowest_score='300', highest_score='', average_score='',
                                     admission_rank='', tuition_fee='')
        cls.ve_ids = []
        for k, low in enumerate(VE_VALS):
            am = AdmissionMajorCode.objects.create(admission_code=ve_code, candidate_type='GS',
                                                   major_code='8%02d' % k, major=cls.maj)
            AdmissionData.objects.create(admission_major=am, planned_enrollment='10',
                                         lowest_score=str(low), highest_score='',
                                         average_score='', admission_rank='', tuition_fee='')
            cls.ve_ids.append(am.id)

    def setUp(self):
        self.gen = HungarianPlanGenerator()
        self._cfg_backup = copy.deepcopy(settings.AI_ANALYSIS_CONFIG)
        self.keys = []
        self.addCleanup(self._restore)
        # 🔴 Redis 不受 TestCase 事务保护 ⇒ 池缓存会跨用例/跨类存活。不清的话，
        #    「首次必为未命中」这类断言会随执行顺序翻转（本文件首跑即因此假红）。
        _rev = CacheManager.get_data_revision()
        for et, ct in (('GK', 'WL'), ('VE', 'GS')):
            for yr in (2024, 2025, 2026):
                for el, nat in MAIN + (('JC', 'SF'),):
                    k = CacheManager.get_key('ai_analysis', 'tier_anchor',
                                             'r%s:%s:%s:%s:%s/%s' % (_rev, et, ct, yr, el, nat))
                    self.keys.append(k)
                    CacheManager.delete(k)

    def _restore(self):
        cfg = settings.AI_ANALYSIS_CONFIG
        cfg.clear()
        cfg.update(self._cfg_backup)
        for k in self.keys:
            CacheManager.delete(k)
        ScoreRankConverter.clear_cache()

    def track(self, et, ct, yr, tier):
        k = CacheManager.get_key('ai_analysis', 'tier_anchor',
                                 'r%s:%s:%s:%s:%s/%s' % (CacheManager.get_data_revision(),
                                                         et, ct, yr, tier[0], tier[1]))
        self.keys.append(k)
        return k

    def stu(self, score='483', rank='', year=2026, exam='GK', ct='WL', sid=999201):
        return Student(id=sid, name='', gender='M', exam_province='福建', admission_year=year,
                       exam_type=exam, candidate_type=ct, optional_subjects='', score=score,
                       rank=rank, origin_area='')

    def anchor(self, student=None, **kw):
        return self.gen._resolve_tier_anchor(student or self.stu(), **kw)


class TestAnchorPool(TierFixtureMixin, TestCase):
    def test_pool_stats_and_cache_equivalence(self):
        tier = ('UG', 'PU')
        st = self.gen._tier_pool('GK', 'WL', 2025, tier)
        self.track('GK', 'WL', 2025, tier)
        self.assertEqual(st['n'], 10)
        self.assertEqual(st['p40'], 400)                       # 手算：升序第 5 小（索引 4）
        self.assertEqual(st['p50'], 420)
        self.assertEqual(st['p_max'], 500)
        self.assertEqual(st['p40'], _oracle_p40(POOLS[tier + (2025,)]))
        self.assertFalse(st['from_cache'])                     # 首次必为未命中（§11.2 陷阱一的前提）
        again = self.gen._tier_pool('GK', 'WL', 2025, tier)
        self.assertTrue(again['from_cache'])
        self.assertEqual(again['scores'], st['scores'])        # 命中与重算逐位相等（判据 9/12）

    def test_pool_is_full_archive_not_window(self):
        """词 §3.1：锚点池必须查全量档案，不得用窗口内的数据（limit 调小池子不许变）。"""
        before = {t: self.gen._tier_pool('GK', 'WL', 2025, t)['n'] for t in MAIN}
        cw = settings.AI_ANALYSIS_CONFIG['candidate_window']
        old = dict(cw['limit_by_exam'])
        cw['limit_by_exam'] = {'GK': 1, 'VE': 1}
        try:
            win = len(self.gen._get_candidate_majors(self.stu(score='400', year=2025), {},
                                                     risk_preference='balanced'))
            after = {t: self.gen._tier_pool('GK', 'WL', 2025, t)['n'] for t in MAIN}
        finally:
            cw['limit_by_exam'] = old
        self.assertEqual(win, 1)                               # 窗口确实被压到 1
        self.assertEqual(after, before)                         # 锚点 n 一动不动

    def test_non_main_natures_excluded(self):
        a = self.anchor(eq_score=400.0)
        self.assertEqual(set(a['tiers']), {'UG/PU', 'UG/PR', 'JC/PU', 'JC/PR'})
        self.assertTrue(AdmissionData.objects.filter(
            admission_major__admission_code__university__school_nature='SF').exists())
        self.assertNotIn('SF', json.dumps(a['tiers'], ensure_ascii=False))
        # SF 候选仍进窗口（不丢候选），但不参与任何池
        sf_id = self.ids[('JC', 'SF', 2025)][0]
        win = [m.id for m in self.gen._get_candidate_majors(self.stu(year=2025), {},
                                                           risk_preference='balanced')]
        self.assertIn(sf_id, win)


class TestResolveRule(TierFixtureMixin, TestCase):
    def test_matches_oracle_on_five_eq_levels(self):
        for eq in (520.0, 430.0, 400.0, 330.0, 250.0):
            for p_lo in (0.50, 0.85, 0.95):
                settings.AI_ANALYSIS_CONFIG['tier_anchor']['p_lo'] = p_lo
                a = self.anchor(eq_score=eq)
                tgt, dsm, deg, reasons = _oracle_resolve(eq, p_lo)
                self.assertEqual(a['target_tier'], tgt, (eq, p_lo))
                self.assertEqual(a['delta_safe_min'], dsm, (eq, p_lo))
                self.assertEqual(a['degraded'], deg, (eq, p_lo))
                self.assertEqual({t: v['reason'] for t, v in a['tiers'].items()}, reasons, (eq, p_lo))
        settings.AI_ANALYSIS_CONFIG['tier_anchor']['p_lo'] = 0.85

    def test_anchor_year_strictly_before_student_year(self):
        """M4-3-OC-5：只能用报考年之前的数据（🔴 禁回落当年）。"""
        self.assertEqual(self.gen._anchor_year('GK', 'WL', 2025), 2024)   # 当年有分也不许取
        self.assertEqual(self.gen._anchor_year('GK', 'WL', 2026), 2025)
        self.assertIsNone(self.gen._anchor_year('GK', 'WL', 2024))        # 无更早数据 ⇒ None
        self.assertIsNone(self.gen._anchor_year('GK', 'WL', None))
        self.assertIsNone(self.gen._anchor_year('GK', 'ZZ', 2025))
        for y in (2023, 2024, 2025, 2026):
            got = self.gen._anchor_year('GK', 'WL', y)
            self.assertTrue(got is None or got < y, (y, got))             # 🔴 铁律

    def test_anchor_weak_flag(self):
        """词 §3.5：target_tier 的 n < pool_min_n ⇒ 只置 anchor_weak 标记，🔴 不改变计算结果。"""
        a = self.anchor(eq_score=430.0)                                # n=10 < 默认 30
        self.assertEqual(a['target_tier'], 'UG/PR')
        self.assertEqual(a['delta_safe_min'], 80.0)
        self.assertTrue(a['anchor_weak'])
        cfg = settings.AI_ANALYSIS_CONFIG['tier_anchor']
        cfg['pool_min_n'] = 5                                          # n=10 >= 5
        b = self.anchor(eq_score=430.0)
        self.assertFalse(b['anchor_weak'])
        self.assertEqual(b['delta_safe_min'], 80.0)                      # 标记不影响任何数值
        cfg['pool_min_n'] = 100
        self.assertTrue(self.anchor(eq_score=430.0)['anchor_weak'])
        self.assertEqual(self.anchor(eq_score=430.0)['delta_safe_min'], 80.0)

    def test_degrades_without_raising_or_losing_candidates(self):
        """判据 13／判据 6b 前提：VE 无一分一段表 ⇒ E=None ⇒ degraded='no_eq'，不重判、不丢候选。"""
        ve = self.stu(exam='VE', ct='GS', score='600', year=2025)
        a = self.anchor(ve)
        self.assertEqual(a['y_ref'], 2024)               # VE 池有分 ⇒ 参考年定得住
        self.assertEqual(a['degraded'], 'no_eq')          # 但换不出等位分
        self.assertIsNone(a['delta_safe_min'])
        self.assertEqual(a['regraded']['safe_to_stable'], 0)
        grads = {1: 'safe'}
        self.gen._regrade_gradients({1: 20.0}, grads, a, self.gen._tier_cfg())
        self.assertEqual(grads[1], 'safe')                 # 降级 ⇒ 内核原判一字不动
        win = [m.id for m in self.gen._get_candidate_majors(ve, {}, risk_preference='balanced')]
        self.assertEqual(sorted(win), sorted(self.ve_ids))  # 🔴 候选一个不丢

    def test_regrade_boundaries_and_counters(self):
        a = self.anchor(eq_score=430.0)
        dsm = a['delta_safe_min']
        gaps = {1: dsm + 500, 2: dsm - 1, 3: dsm, 4: -10.0, 5: 0.0, 6: None}
        grads = {1: 'safe', 2: 'safe', 3: 'stable', 4: 'rush', 5: 'safe', 6: 'stable'}
        out = self.gen._regrade_gradients(gaps, grads, a, self.gen._tier_cfg(), rush_max=-5.0)
        self.assertEqual(out[1], 'pillow')           # M4-3-OC-6：Δ ≥ Dmin+d_safe ⇒ 划入垫层
        self.assertEqual(out[2], 'stable')            # [rush.max, Dmin) ⇒ safe 改 stable
        self.assertEqual(out[3], 'safe')              # Δ == Dmin ⇒ stable 改 safe（>= 取等号）
        self.assertEqual(out[4], 'rush')              # rush 边界保留不动
        self.assertEqual(out[5], 'stable')
        self.assertEqual(out[6], 'stable')            # gap=None ⇒ 不重判
        self.assertEqual(a['regraded']['safe_to_stable'], 2)
        self.assertEqual(a['regraded']['stable_to_safe'], 1)
        self.assertEqual(a['regraded']['safe_to_pillow'], 1)
        self.assertEqual(a['regraded']['safe_deep_flagged'], 0)   # 判据 8：Δ=500 已归 pillow，不再算「过深」

    def test_fit_only_safe_branch_changes(self):
        cfg = self.gen._tier_cfg()
        d, w = 100.0, cfg['d_safe']
        self.assertEqual(self.gen._calculate_gradient_fit(100.0, 'safe', 'safe', {}, d, w), 1.0)
        self.assertEqual(self.gen._calculate_gradient_fit(125.0, 'safe', 'safe', {}, d, w), 0.5)
        self.assertEqual(self.gen._calculate_gradient_fit(75.0, 'stable', 'safe', {}, d, w), 0.5)
        self.assertEqual(self.gen._calculate_gradient_fit(300.0, 'safe', 'safe', {}, d, w), 0.0)
        self.assertEqual(self.gen._calculate_gradient_fit(-30.0, 'rush', 'rush', {}, d, w), 1.0)   # 原样
        self.assertEqual(self.gen._calculate_gradient_fit(0.0, 'stable', 'stable', {}, d, w), 1.0)  # 原样
        for dsm in (None, 100.0):                                          # 判据 6b 前提
            self.assertEqual(self.gen._calculate_gradient_fit(50.0, None, 'safe', {}, dsm, w), 0.5)
        # 🔴 M4-3-O7 判据 9：safe 位「同档不封顶／异档封顶中性 0.5」
        #   同档：与异档同一公式，不受 cap 影响（125.0/300.0 两条既有断言已覆盖）
        #   异档：即使 gap 恰好等于 DSM（原值 1.0），也只能拿 0.5
        self.assertEqual(self.gen._calculate_gradient_fit(d, 'stable', 'safe', {}, d, w), 0.5)
        self.assertEqual(self.gen._calculate_gradient_fit(d, 'rush', 'safe', {}, d, w), 0.5)
        self.assertEqual(self.gen._calculate_gradient_fit(d + 10.0, 'stable', 'safe', {}, d, w), 0.5)
        self.assertEqual(self.gen._calculate_gradient_fit(d - 10.0, 'stable', 'safe', {}, d, w), 0.5)
        #   异档且原值已低于 cap ⇒ 保持原值，不因 cap 抬高
        self.assertEqual(self.gen._calculate_gradient_fit(d - 30.0, 'stable', 'safe', {}, d, w), 0.4)
        self.assertEqual(self.gen._calculate_gradient_fit(d + 30.0, 'stable', 'safe', {}, d, w), 0.4)

        # 🔴 M4-3-OC-6 判据 5：垫位方向性——目标 Δ = DeltaSafeMin + d_safe；dsm=None ⇒ 中性 0.5
        self.assertEqual(self.gen._calculate_gradient_fit(d + w, 'pillow', 'pillow', {}, d, w), 1.0)
        self.assertEqual(self.gen._calculate_gradient_fit(d, 'pillow', 'pillow', {}, d, w), 0.0)
        self.assertEqual(self.gen._calculate_gradient_fit(d + w, 'pillow', 'pillow', {}, None, w), 0.5)

        # 🔴 M4-3-O6 判据 1：单侧——过界不罚。改前这两点均为 0.0，改后恒 1.0。
        self.assertEqual(self.gen._calculate_gradient_fit(d + 2 * w, 'pillow', 'pillow', {}, d, w), 1.0)
        self.assertEqual(self.gen._calculate_gradient_fit(d + 3 * w, 'pillow', 'pillow', {}, d, w), 1.0)

    def test_slot_counts_vs_legacy_and_switch(self):
        w = self.gen.risk_weights['balanced']
        self.assertEqual([self.gen._assign_gradient(i, 40, w) for i in (0, 15, 25, 35)],
                         ['rush', 'stable', 'stable', 'safe'])            # 旧 30/50/20 三段，本笔未动
        counts = {'rush': 10, 'stable': 10, 'safe': 10, 'pillow': 10}
        seq = [self.gen._assign_gradient(i, 40, w, counts=counts) for i in range(40)]
        self.assertEqual([seq.count(x) for x in ('rush', 'stable', 'safe', 'pillow')], [10, 10, 10, 10])
        self.assertEqual((seq[9], seq[10], seq[29], seq[30], seq[39]),
                         ('rush', 'stable', 'safe', 'pillow', 'pillow'))
        self.assertEqual(self.gen._slot_ratio_counts('GK', 'balanced'), counts)
        # 🔴 判据 3（M4-3-OC-6）：aggressive/conservative 已下线 ⇒ 一律取 balanced 那套，且不得为 None
        self.assertEqual(self.gen._slot_ratio_counts('GK', 'aggressive'), counts)
        self.assertEqual(self.gen._slot_ratio_counts('GK', 'conservative'), counts)
        settings.AI_ANALYSIS_CONFIG['tier_anchor']['enabled'] = False
        self.assertIsNone(self.gen._slot_ratio_counts('GK', 'balanced'))   # §8 回退③
        self.assertEqual(self.gen._candidate_window_signature('balanced').split(':')[-1], 'tieroff')

    def test_tier_segment_in_key(self):
        """判据 12：只改 p_lo ⇒ 方案键 md5 必变；未传 anchor 时也绝不得误落 tieroff。"""
        cfg = settings.AI_ANALYSIS_CONFIG['tier_anchor']
        a85 = self.anchor(eq_score=430.0)
        k85 = self.gen._generate_cache_key(7, 'balanced', anchor_tag=self.gen._anchor_tag(a85))
        self.assertEqual(self.gen._candidate_window_signature(
            'balanced', anchor_tag=self.gen._anchor_tag(a85)),
            'soft:30:L3400/1300:gapeq:tierp0.85:d50@Y%s' % a85['y_ref'])
        cfg['p_lo'] = 0.80
        a80 = self.anchor(eq_score=430.0)
        k80 = self.gen._generate_cache_key(7, 'balanced', anchor_tag=self.gen._anchor_tag(a80))
        self.assertNotEqual(k85, k80)
        bare = self.gen._generate_cache_key(7, 'balanced')                 # 不传 anchor 的调用方
        self.assertIn('tierp0.8:d50', self.gen._candidate_window_signature('balanced'))
        self.assertNotEqual(bare, k85)
        cfg['p_lo'] = 0.85
        cfg['enabled'] = False
        self.assertNotEqual(self.gen._generate_cache_key(7, 'balanced'), k85)


class TestVolunteerOrdering(TierFixtureMixin, TestCase):
    def test_gap_ascending_then_slot_number_when_off(self):
        import numpy as np
        majors = list(AdmissionMajorCode.objects.filter(
            id__in=self.ids[('JC', 'PR', 2025)]).select_related(
                'admission_code__university', 'major'))
        vals = [400.0, 10.0, None, 120.0, -30.0, 60.0, 2.0, 55.0, 70.0, 90.0]
        gaps = dict(zip([m.id for m in majors], vals))
        grads = {m.id: ('rush' if g is not None and g < -5 else
                        (None if g is None else ('safe' if g >= 110 else 'stable')))
                 for m, g in zip(majors, vals)}
        assignment = (np.arange(len(majors)), np.arange(len(majors)))
        a = self.anchor(eq_score=430.0)
        res = self.gen._generate_result(self.stu(), majors, grads, gaps, assignment,
                                        'balanced', None, tier_anchor=a)
        items = res['optimal_plan']
        self.assertEqual([it['volunteer_index'] for it in items], list(range(1, len(majors) + 1)))
        nums = [it['score_gap'] for it in items if it['score_gap'] is not None]
        self.assertEqual(nums, sorted(nums))                    # 判据 10：Δ 升序
        tail = [it['score_gap'] for it in items][len(nums):]
        self.assertTrue(all(v is None for v in tail))           # Δ=None 全部排末尾
        self.assertIn('tier_anchor_debug', res)                 # §4.6 缺字段＝未完成
        settings.AI_ANALYSIS_CONFIG['tier_anchor']['enabled'] = False
        res2 = self.gen._generate_result(self.stu(), majors, grads, gaps, assignment,
                                         'balanced', None,
                                         tier_anchor=self.gen._resolve_tier_anchor(self.stu()))
        self.assertEqual([it['volunteer_index'] for it in res2['optimal_plan']],
                         list(range(1, len(majors) + 1)))       # §8 回退④：退回席位号
        self.assertEqual(res2['optimal_plan'][0]['score_gap'], 400.0)   # 未重排 ⇒ 仍是原行序首位
