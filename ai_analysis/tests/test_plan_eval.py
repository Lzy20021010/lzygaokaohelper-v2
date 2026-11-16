# -*- coding: utf-8 -*-
"""M4-3 单测：只测**匹配/指标算法与边界**（词 §三/§五）。

🔴 不触网、不建库数据：generator 注入 fake；DB 路径（db: get / 窗口实测）不在单测覆盖内。
"""
from unittest.mock import MagicMock

from django.test import SimpleTestCase

from ai_analysis.evaluation.dataset import EvalCase
from ai_analysis.evaluation.plan_eval import (
    EphemeralSeq, ShortCircuitSuspect, build_student, ceiling_of, compute_plan_metrics,
    generate_for_case, gradient_dist_of, macro, macro_block)


def mk(case_id='C1', ids=(1, 2, 3, 4), **over):
    base = dict(case_id=case_id, task_type='plan', exam_province='FJ',
                admission_year=2025, exam_type='GK', candidate_type='WL',
                optional_subjects='BI,PO', gender='M', score=413, rank=139772,
                origin_area='福建省福州市', raw_demand='文本' + case_id, expect_type='hit',
                expected_hits='', plan_expect='必须=公办', notes='单测素材',
                existing_student_id=None, expected_admission_data_ids=tuple(ids))
    base.update(over)
    return EvalCase(**base)


def item(u, m):
    return {'university_name': u, 'major_name': m}


class TestMetrics(SimpleTestCase):
    def test_adoption_coverage_unmatchable_excluded_from_denominator(self):
        # 4 条生成：2 条可匹配（1 条命中 E）、1 条 major_name=None、1 条库内查无
        c = mk(ids=(10, 11))
        plan = [item('A院', '甲专业'), item('B院', '乙专业'), item('C院', None), item('D院', '丁专业')]
        resolve = lambda u, m, y, ct: {('A院', '甲专业'): (10, 99),
                                       ('B院', '乙专业'): (77,),
                                       ('D院', '丁专业'): ()}.get((u, m), ())
        m, detail = compute_plan_metrics(c, plan, resolve_fn=resolve)
        self.assertEqual(m['total_slots'], 4)
        self.assertEqual(m['matchable'], 2)          # C院(None) 与 D院(查无) 都不进分母
        self.assertEqual(m['adopted'], 1)            # A院 ids∩E={10}
        self.assertAlmostEqual(m['adoption'], 0.5)
        self.assertAlmostEqual(m['modify'], 0.5)
        self.assertAlmostEqual(m['unmatchable_rate'], 0.5)
        self.assertAlmostEqual(m['coverage'], 0.5)   # E={10,11}，∪ids={10,99,77} ⇒ 命中1/2
        self.assertEqual([d['reason'] for d in detail],
                         ['major_name 为空', '库内无此「院校＋专业」（反查候选集为空）'])

    def test_all_unmatchable_adoption_null_not_zero(self):
        c = mk(ids=(10,))
        m, detail = compute_plan_metrics(c, [item('X院', None), item('Y院', '')],
                                         resolve_fn=lambda *a: ())
        self.assertIsNone(m['adoption'])             # |M|=0 ⇒ null（红线 4）
        self.assertIsNone(m['modify'])
        self.assertEqual(m['matchable'], 0)

    def test_empty_expected_ratio_null(self):
        c = mk(ids=())
        m, _ = compute_plan_metrics(c, [item('A院', '甲专业')],
                                    resolve_fn=lambda u, m_, y, ct: (1,))
        self.assertIsNone(m['coverage'])
        self.assertIsNone(m['adoption'])             # S5 口径：E 空 ⇒ 全案不可评（null，不当 0）
        self.assertIsNone(m['modify'])

    def test_ceiling_pure(self):
        self.assertAlmostEqual(ceiling_of((1, 2, 3, 4), (1, 2, 9)), 0.5)
        self.assertIsNone(ceiling_of((), (1,)))       # E 空 ⇒ null
        self.assertEqual(ceiling_of((1,), ()), 0.0)   # 真 0（窗口不含任何 E），区别于 null

    def test_gradient_dist_ungraded(self):
        res = {'gradient_distribution': {'rush': {'count': 0}, 'stable': {'count': 0},
                                         'safe': {'count': 0}}, 'ungraded_count': 30}
        d = gradient_dist_of(res)
        self.assertEqual(d, {'rush': 0, 'stable': 0, 'safe': 0, 'ungraded': 30})

    def test_macro_null_handling(self):
        rows = [{'adoption': 0.5, 'coverage': None, 'ceiling': 0.5},
                {'adoption': None, 'coverage': None, 'ceiling': 1.0}]
        blk = macro_block(rows)
        self.assertEqual(blk['adoption'], 0.5)
        self.assertEqual(blk['n_scored_adoption'], 1)
        self.assertEqual(blk['ceiling'], 0.75)
        self.assertEqual(blk['n_scored_ceiling'], 2)
        self.assertIsNone(blk['coverage'])
        self.assertEqual(blk['n_scored_coverage'], 0)


class TestBuildStudent(SimpleTestCase):
    def test_ephemeral_no_db_sentinel_id(self):
        c = mk('C1')
        seq = EphemeralSeq()
        student, source = build_student(c, seq)
        self.assertEqual(source, 'ephemeral')
        self.assertTrue(student._state.adding)        # 从未落库
        self.assertEqual(student.id, 900_001)         # 哨兵递增
        self.assertEqual(student.score, '413')        # 🔴 CharField ⇒ str
        self.assertEqual(student.rank, '139772')
        self.assertEqual(student.name, '')            # 空名一等公民（DATA-7）
        self.assertEqual(student.optional_subjects, 'BI,PO')

    def test_ephemeral_rank_empty_for_ve(self):
        c = mk('C8', exam_type='VE', candidate_type='GS', rank=None)
        student, _ = build_student(c, EphemeralSeq())
        self.assertEqual(student.rank, '')


class TestCacheStub(SimpleTestCase):
    def test_get_set_counts_and_hits_zero(self):
        from ai_analysis.services import PlanGenerator as pg_mod

        class FakeGen:
            def generate_optimal_plan(self, student, risk_preference='balanced', **kw):
                cm = pg_mod.CacheManager                  # 在 patch 上下文内 ⇒ MagicMock
                cm.get('k'); cm.set('k', {})
                return {'optimal_plan': [], 'ungraded_count': 0,
                        'gradient_distribution': {}}

        student = MagicMock()
        res, elapsed, gc, sc, hits = generate_for_case(FakeGen(), student, 'balanced',
                                                       min_elapsed=0.0)
        self.assertEqual((gc, sc, hits), (1, 1, 0))
        self.assertEqual(res['optimal_plan'], [])

    def test_get_more_than_once_fails(self):
        from ai_analysis.services import PlanGenerator as pg_mod

        class FakeGen2:
            def generate_optimal_plan(self, student, risk_preference='balanced', **kw):
                cm = pg_mod.CacheManager
                cm.get('k'); cm.get('k2')                 # 两次 get ⇒ 断言应炸
                return {'optimal_plan': []}

        with self.assertRaises(AssertionError):
            generate_for_case(FakeGen2(), MagicMock(), 'balanced', min_elapsed=0.0)

    def test_elapsed_floor_raises_short_circuit(self):
        class FastGen:
            def generate_optimal_plan(self, student, risk_preference='balanced', **kw):
                from ai_analysis.services import PlanGenerator as pg_mod
                pg_mod.CacheManager.get('k')
                return {'optimal_plan': []}

        with self.assertRaises(ShortCircuitSuspect):
            generate_for_case(FastGen(), MagicMock(), 'balanced')   # 默认 0.1s 下限
