# -*- coding: utf-8 -*-
"""M4-GAP-1 单测：`gap` 口径由裸分差改为**等位分差**（词 §4 判据 1/2/3/5/6/7 ＋ §6 回退开关）。

合成一分一段表**按年份错位**——`score_rank_seed` 那张各年同斜率的表不行：它让 `rank_to_score`
与 `score_to_rank` 跨年也互逆，恰好复现本笔要修的「静默退化」，无法用来证伪。错位规则：

    cumulative(score, Y) = (700 - score) * 100 + (Y - 2020) * 800     （score 200..700，步长 5）

⇒ 位次 23800（＝510 分在 2026 年表的位次）在 2025/2024/2023 的等位分为 500/490/485；
⇒ 档案位次 25000 在 2026 年表对应 495 分（与档案分数 510 刻意不一致，模拟真实档案）。
只连测试库（TestCase 事务回滚，🔴 零生产写库）、不触网、不调 LLM。
"""
import contextlib
import copy
import logging

from django.conf import settings
from django.test import TestCase

from ai_analysis.services.GradientCalculator import GradientCalculator
from ai_analysis.services.GradientPredictor import GradientPredictor
from ai_analysis.services.PlanGenerator import HungarianPlanGenerator
from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
from core_data.models import (AdmissionCode, AdmissionData, AdmissionMajorCode,
                              MajorCatalog, ScoreRankTable, University)
from workflow.models import Student

STUDENT_YEAR = 2026
STUDENT_SCORE = '510'
RANK = 25000
EQ_OF_RANK = 495                   # rank_to_score(25000, GK, WL, 2026)
R_OF_SCORE = 23800                 # score_to_rank(510, GK, WL, 2026)
EQ_BY_YEAR = {2025: 500, 2024: 490, 2023: 485}
HIST_LOWEST = {2025: 480, 2024: 474, 2023: 460}


def _cum(score, year):
    return (700 - score) * 100 + (year - 2020) * 800


def seed_shifted_tables(candidate_types=('WL', 'GS')):
    rows = []
    for y in (2023, 2024, 2025, 2026):
        for ct in candidate_types:
            for score in range(200, 701, 5):
                rows.append(ScoreRankTable(
                    province='FJ', exam_type='GK', candidate_type=ct, admission_year=y,
                    score=score, count=100, cumulative=_cum(score, y),
                    source='test-seed', remark='M4-GAP-1 等位分错位表'))
    ScoreRankConverter.clear_cache()
    ScoreRankTable.objects.bulk_create(rows, ignore_conflicts=True)


@contextlib.contextmanager
def window_log_capture():
    """抓 `候选窗口分数带预筛` 的 extra（§3.5 留痕），供口径字段断言。"""
    seen = []

    class Cap(logging.Handler):
        def emit(self, rec):
            if getattr(rec, 'msg', '') == '候选窗口分数带预筛':
                seen.append({k: getattr(rec, k, None) for k in
                             ('gap_mode', 'rank', 'rank_year', 'eq_rows', 'raw_rows',
                              'window_delta_range', 'pool_total', 'window_size')})

    lg = logging.getLogger('ai_analysis.services.PlanGenerator')
    h, lvl = Cap(), lg.level
    lg.addHandler(h)
    lg.setLevel(logging.INFO)
    try:
        yield seen
    finally:
        lg.removeHandler(h)
        lg.setLevel(lvl)


class GapFixtureMixin:
    @classmethod
    def setUpTestData(cls):
        # 🔴 测试纪律（本笔首跑踩过坑，已在报告 §7 登记）：合成表必须写在 setUpTestData——
        # Django 只对 setUpTestData 做「类级 atomic ＋ 结束回滚」，写在 setUpClass 的行会
        # 永久留在 --keepdb 复用的测试库里；一旦与其它模块的同键种子行相撞
        # （bulk_create(ignore_conflicts=True) 会静默保留先写入的那一份），
        # 就会出现「本模块全绿、后继模块假红」的跨类污染。
        super().setUpTestData()
        seed_shifted_tables()
        cls.addClassCleanup(ScoreRankConverter.clear_cache)

    def setUp(self):
        self.gen = HungarianPlanGenerator()
        self.pred = GradientPredictor()
        self._cfg_backup = copy.deepcopy(settings.AI_ANALYSIS_CONFIG)
        self.addCleanup(self._restore_cfg)
        self.switch('eq')

    def _restore_cfg(self):
        cfg = settings.AI_ANALYSIS_CONFIG
        cfg.clear()
        cfg.update(self._cfg_backup)
        ScoreRankConverter.clear_cache()

    def switch(self, mode):
        settings.AI_ANALYSIS_CONFIG['gap_mode'] = mode

    def set_limit(self, **lim):
        settings.AI_ANALYSIS_CONFIG['candidate_window']['limit_by_exam'].update(lim)

    def mk_student(self, score=STUDENT_SCORE, rank=str(RANK), exam='GK', ct='WL',
                   year=STUDENT_YEAR, sid=999101):
        return Student(id=sid, name='', gender='M', exam_province='FJ', admission_year=year,
                       exam_type=exam, candidate_type=ct, optional_subjects='', score=score,
                       rank=rank, origin_area='')

    def mk_major(self, year, lowest, seq, ct='WL', exam='GK'):
        """同一院校×同一专业目录×同类别，只在 AdmissionCode.admission_year 上不同
        （真实数据结构：年份挂在 AdmissionCode 上，AdmissionData 自身无年份字段）。"""
        uni, _ = University.objects.get_or_create(
            school_code='9%04d' % seq,
            defaults=dict(name='等位分测试学院%03d' % seq, school_nature='1', education_level='1',
                          governing_body='福建省', region='福建', city='福州市', region_type='1',
                          city_type='1'))
        mc, _ = MajorCatalog.objects.get_or_create(
            major_code='9%06d' % seq,
            defaults=dict(major_name='等位分测试专业%03d' % seq, major_category='测试大类',
                          sub_category='测试小类'))
        code, _ = AdmissionCode.objects.get_or_create(
            admission_year=year, exam_type=exam, university=uni, project_code='%04d' % (seq % 10000),
            defaults=dict(project_name='等位分测试项目%03d' % seq))
        am = AdmissionMajorCode.objects.create(admission_code=code, candidate_type=ct,
                                               major_code='901', major=mc)
        AdmissionData.objects.create(admission_major=am, planned_enrollment='10',
                                     lowest_score=str(lowest), highest_score='', average_score='',
                                     admission_rank='', tuition_fee='')
        return am

    def mk_history(self, seq=7001):
        """2025/2024/2023 三条跨年兄弟记录，返回 2025 那条（考生报考年 2026）。"""
        rows = {}
        for y in (2025, 2024, 2023):
            rows[y] = self.mk_major(y, HIST_LOWEST[y], seq)
        return rows[2025]

    def mk_pool_2026(self):
        """窗口池：全部落在考生报考年 2026（池按 admission_year 单年过滤，真实结构）。"""
        x = self.mk_major(2026, 505, 6001)      # |raw|=5   |eq|=10
        z = self.mk_major(2026, 498, 6002)      # |raw|=12  |eq|=3
        y = self.mk_major(2026, 470, 6003)      # |raw|=40  |eq|=25
        return x, y, z


class TestYearWiring(GapFixtureMixin, TestCase):
    """判据 1/2/3：year＝报考年、等位分非恒等、逐年各自换算、最新一年进参照。"""

    def test_predict_with_student_year(self):
        am = self.mk_history()
        stu = self.mk_student(rank='')
        r = self.pred.predict(stu, am, year=STUDENT_YEAR)
        sg = r['score_gap']
        self.assertEqual(sg['student_rank'], R_OF_SCORE)               # 判据 1：位次按 2026 年表
        self.assertEqual(sg['grading_year'], STUDENT_YEAR)
        self.assertEqual(sg['gap_mode'], 'eq')
        eq = {int(k): v for k, v in sg['student_eq_scores'].items()}
        self.assertEqual([eq[2025], eq[2024], eq[2023]], [500, 490, 485])
        self.assertNotIn(int(STUDENT_SCORE), list(eq.values()))         # 判据 2：非恒等（≠510）
        gaps = {int(k): v for k, v in sg['gaps'].items()}               # 判据 3：逐年 gap 各不相同
        self.assertEqual([gaps[2025], gaps[2024], gaps[2023]], [20, 16, 25])
        self.assertEqual(len({gaps[2025], gaps[2024], gaps[2023]}), 3)
        self.assertEqual(sorted(gaps), [2023, 2024, 2025])              # 2025（最新一年）已进参照
        self.assertIn('2026年表换算', '；'.join(r['basis']))             # §3.2 审计可见

    def test_predict_without_year_still_uses_candidate_year(self):
        """🔴 残留缺口留证（词卡 §3 未列 `GradientPredictor`）：predict 自身把 year=None
        抢先填成候选录取年 ⇒ §3.2 的「优先取考生报考年」只在**直接调 calculate()** 的路径
        （agent 工具链 `_calc_gradient`）生效。本用例锁死现状，防止被误读成「predict 层也修好了」。"""
        am = self.mk_history()
        stu = self.mk_student(rank='')
        sg = self.pred.predict(stu, am)['score_gap']
        self.assertEqual(sg['grading_year'], 2025)
        self.assertEqual(sg['student_rank'],
                         ScoreRankConverter.score_to_rank(int(STUDENT_SCORE), 'GK', 'WL', 2025))
        self.assertNotIn(2025, {int(k) for k in sg['gaps']})            # 最新一年被排除（后果三连复现）

    def test_calculate_default_year_prefers_student(self):
        """§3.2：year 缺省优先取 `student.admission_year`（agent 工具走这条路径）。"""
        am = self.mk_history()
        stu = self.mk_student(rank='')
        r = GradientCalculator().calculate(student=stu, admission_major=am,
                                           score=stu.score, rank=stu.rank)
        self.assertEqual(r['score_gap']['grading_year'], STUDENT_YEAR)
        self.assertIn(2025, {int(k) for k in r['score_gap']['gaps']})

    def test_calculate_warns_when_student_year_missing(self):
        am = self.mk_history()
        stu = self.mk_student(rank='', year='')
        with self.assertLogs('ai_analysis.services.GradientCalculator', level='WARNING') as cm:
            r = GradientCalculator().calculate(student=stu, admission_major=am,
                                               score=stu.score, rank='')
        self.assertEqual(r['score_gap']['grading_year'], 2025)          # 回落候选年，但不再静默
        self.assertTrue(any('等位分可能退化' in m for m in cm.output), cm.output)


class TestWindowEquivalentScore(GapFixtureMixin, TestCase):
    """§3.3：窗口 Δ 以「位次→等效分」为准；换算失败逐条降级裸分差，不丢候选。"""

    def test_window_order_follows_equivalent_score(self):
        x, y, z = self.mk_pool_2026()
        stu = self.mk_student()
        self.set_limit(GK=1, VE=1)
        head_eq = [m.id for m in self.gen._get_candidate_majors(stu, {}, risk_preference='balanced')]
        self.switch('raw')
        head_raw = [m.id for m in self.gen._get_candidate_majors(stu, {}, risk_preference='balanced')]
        self.assertEqual(head_raw, [x.id])                              # 裸分差：X 最近
        self.assertEqual(head_eq, [z.id])                               # 等位分：Z 最近 ⇒ 换尺子
        self.assertNotEqual(head_eq, head_raw)

    def test_window_logs_gap_mode_and_rank(self):
        self.mk_pool_2026()
        stu = self.mk_student()
        with window_log_capture() as seen:
            self.gen._get_candidate_majors(stu, {}, risk_preference='balanced')
        row = seen[-1]
        self.assertEqual(row['gap_mode'], 'eq')
        self.assertEqual(row['rank'], RANK)                             # 档案位次优先（§2 ①）
        self.assertEqual(int(row['rank_year']), STUDENT_YEAR)
        self.assertEqual(row['eq_rows'], 3)
        self.assertEqual(row['raw_rows'], 0)

    def test_window_delta_uses_archive_rank_not_score(self):
        """位次与分数不一致时 Δ 必须以位次为准——这才是「等位分」的产品语义。"""
        self.mk_pool_2026()
        self.assertEqual(ScoreRankConverter.rank_to_score(RANK, 'GK', 'WL', STUDENT_YEAR), EQ_OF_RANK)
        with window_log_capture() as seen:
            self.gen._get_candidate_majors(self.mk_student(), {}, risk_preference='balanced')
        lo, hi = seen[-1]['window_delta_range']
        self.assertEqual(hi, EQ_OF_RANK - 470)                          # +25（不是 510-470=+40）
        self.assertEqual(lo, min(EQ_OF_RANK - 505, EQ_OF_RANK - 498))   # -10

    def test_ve_falls_back_without_losing_candidates(self):
        """判据 4：VE 无一分一段表（BC-1）⇒ 逐条降级裸分差，候选数一条不许少。"""
        self.assertIsNone(ScoreRankConverter.rank_to_score(1, 'VE', 'GS', STUDENT_YEAR))
        ve = self.mk_major(2026, 640, 6101, ct='GS', exam='VE')
        stu = self.mk_student(exam='VE', ct='GS', score='600', rank='')
        got = [m.id for m in self.gen._get_candidate_majors(stu, {}, risk_preference='balanced')]
        self.assertEqual(got, [ve.id])
        with window_log_capture() as seen:
            self.gen._get_candidate_majors(stu, {}, risk_preference='balanced')
        self.assertEqual(seen[-1]['gap_mode'], 'raw')                   # 全程降级 ⇒ 键落 gapraw
        self.assertEqual(seen[-1]['raw_rows'], 1)
        self.switch('raw')
        again = [m.id for m in self.gen._get_candidate_majors(stu, {}, risk_preference='balanced')]
        self.assertEqual(again, got)                                     # 与显式 raw 一致

    def test_rank_and_score_unusable_falls_back(self):
        """判据 5：无位次且分数低于表尾 ⇒ R 取不到 ⇒ 整体降级裸分差，不抛错、不丢候选。"""
        self.mk_pool_2026()
        for score in ('100', '199'):
            self.assertIsNone(ScoreRankConverter.score_to_rank(int(score), 'GK', 'WL', STUDENT_YEAR))
            stu = self.mk_student(score=score, rank='')
            got = [m.id for m in self.gen._get_candidate_majors(stu, {}, risk_preference='balanced')]
            self.assertEqual(len(got), 3, score)
            self.switch('raw')
            raw = [m.id for m in self.gen._get_candidate_majors(stu, {}, risk_preference='balanced')]
            self.assertEqual(raw, got, score)
            self.switch('eq')

    def test_window_deterministic(self):
        """判据 6：同输入连跑两次，窗口与 Δ 逐项相等（(|Δ|, id) 消歧沿用 OC-1）。"""
        self.mk_pool_2026()
        stu = self.mk_student()
        a = [m.id for m in self.gen._get_candidate_majors(stu, {}, risk_preference='balanced')]
        b = [m.id for m in self.gen._get_candidate_majors(stu, {}, risk_preference='balanced')]
        self.assertEqual(a, b)
        with window_log_capture() as seen:
            self.gen._get_candidate_majors(stu, {}, risk_preference='balanced')
            self.gen._get_candidate_majors(stu, {}, risk_preference='balanced')
        self.assertEqual(seen[0]['window_delta_range'], seen[1]['window_delta_range'])


class TestCacheKeyAndSwitch(GapFixtureMixin, TestCase):
    """§3.4 ＋ 判据 7：口径段进缓存键；§6 回退开关；`enabled=False ⇒ legacy` 不变。"""

    def test_signature_carries_gap_mode_segment(self):
        # M4-3-OC-2 之后尾部还有 tier 段 ⇒ 先隔离 tier，单独验 gap 段，再确认段序（gap 在前、tier 在后）
        ta = settings.AI_ANALYSIS_CONFIG.setdefault('tier_anchor', {})
        self.addCleanup(ta.update, {'enabled': True})
        ta['enabled'] = False
        sig_eq = self.gen._candidate_window_signature('balanced')
        self.assertEqual(sig_eq.split(':')[-2], 'gapeq')
        self.assertEqual(sig_eq, 'soft:30:L3400/1300:gapeq:tieroff')   # OC-3 段之后追加，不改前段
        ta['enabled'] = True
        self.assertIn(':gapeq:tierp0.85:d50',
                        self.gen._candidate_window_signature('balanced'))
        ta['enabled'] = False
        k_eq = self.gen._generate_cache_key(7, 'balanced')
        self.switch('raw')
        sig_raw = self.gen._candidate_window_signature('balanced')
        self.assertEqual(sig_raw.split(':')[-2], 'gapraw')
        self.assertNotEqual(k_eq, self.gen._generate_cache_key(7, 'balanced'))   # 判据 7

    def test_switch_raw_reproduces_old_gap(self):
        """§6 回退：'raw' ⇒ 档位 gap 退回「考生分 − 院校线」（＝改动前数值），一键生效。"""
        am = self.mk_history()
        stu = self.mk_student(rank='')
        sg_eq = self.pred.predict(stu, am, year=STUDENT_YEAR)['score_gap']
        self.switch('raw')
        sg_raw = self.pred.predict(stu, am, year=STUDENT_YEAR)['score_gap']
        self.assertEqual(sg_eq['gap_mode'], 'eq')
        self.assertEqual(sg_raw['gap_mode'], 'raw')
        g_raw = {int(k): v for k, v in sg_raw['gaps'].items()}
        for y in (2025, 2024, 2023):
            self.assertEqual(g_raw[y], float(int(STUDENT_SCORE) - HIST_LOWEST[y]))   # 考生分−院校线
        self.assertNotEqual(sg_raw['gap_rep'], sg_eq['gap_rep'])

    def test_legacy_when_window_disabled(self):
        settings.AI_ANALYSIS_CONFIG['candidate_window']['enabled'] = False
        self.switch('raw')
        self.assertEqual(self.gen._candidate_window_signature('balanced'), 'legacy')
