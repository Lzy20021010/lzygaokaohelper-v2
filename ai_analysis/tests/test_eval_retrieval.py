# -*- coding: utf-8 -*-
"""M4-2 单测：只测**指标算法与边界**（词 §4.2 / §五 红线 4）。

🔴 不触网、不连 Milvus、不 import get_search_service / dashscope——searcher 用脚本化
FakeSearcher 注入；本文件在**无网络环境**下必须全绿（词 S6）。
"""
from django.test import SimpleTestCase

from ai_analysis.evaluation.dataset import EvalCase
from ai_analysis.evaluation.retrieval_eval import (
    CONFIGS, _agg_block, compute_metrics, macro, run_eval)


class FakeSearcher:
    """按 query 文本脚本化返回；记录调用 kwargs 供配置断言。"""

    def __init__(self, by_query):
        self.by_query = by_query
        self.calls = []

    def search(self, query=None, criteria=None, top_k=None,
               structured_mode=None, candidate_k=None, **kw):
        self.calls.append({'query': query, 'criteria': criteria, 'top_k': top_k,
                           'structured_mode': structured_mode, 'candidate_k': candidate_k})
        return {'results': [{'admission_data_id': i} for i in self.by_query.get(query, [])]}


def mk(case_id='C1', ids=(1, 2, 3), **over):
    base = dict(case_id=case_id, task_type='retrieval', exam_province='福建',
                admission_year=2025, exam_type='GK', candidate_type='WL',
                optional_subjects='', gender='M', score=500, rank=1000,
                origin_area='', raw_demand='文本' + case_id, expect_type='hit',
                expected_hits='', plan_expect='', notes='单测素材',
                existing_student_id=None,
                expected_admission_data_ids=tuple(ids))
    base.update(over)
    return EvalCase(**base)


class TestMetrics(SimpleTestCase):
    def test_recall_precision_mrr_basic(self):
        m = compute_metrics((1, 2, 3), [9, 1, 7, 4])
        self.assertEqual(m['hit@10'], 1)
        self.assertAlmostEqual(m['recall@10'], 1 / 3)
        self.assertAlmostEqual(m['precision@10'], 1 / 4)   # 交集1 / |R[:10]|=4（词公式：分母=返回规模）
        self.assertEqual(m['first_rank'], 2)
        self.assertEqual(m['mrr'], 0.5)

    def test_zero_return_true_zero_not_null(self):
        # 词 §4.1：返回 0 条但 E 非空 ⇒ recall 是**真 0**；precision 分母 0 ⇒ null
        m = compute_metrics((1, 2, 3), [])
        self.assertEqual(m['recall@100'], 0.0)
        self.assertIsNone(m['precision@100'])
        self.assertEqual(m['mrr'], 0.0)
        self.assertTrue(m['zero_result'])
        self.assertEqual(m['size_ratio'], 0.0)

    def test_empty_expected_all_null(self):
        # S4 反向口径：|E_c|=0 ⇒ 比率类一律 null（不得当 0）；hit@k 保持词公式的二进制 0
        m = compute_metrics((), [1, 2, 3])
        self.assertIsNone(m['recall@100'])
        self.assertIsNone(m['precision@10'])
        self.assertIsNone(m['mrr'])
        self.assertIsNone(m['reach'])
        self.assertIsNone(m['size_ratio'])
        self.assertEqual(m['hit@10'], 0)

    def test_norm_recall_and_reach_alias(self):
        m = compute_metrics((1, 2), [5, 1, 7, 2])
        self.assertEqual(m['reach'], m['recall@100'])
        self.assertEqual(m['norm_recall@10'], 1.0)
        self.assertEqual(m['norm_recall@20'], 1.0)
        self.assertIsNone(m.get('norm_recall@100', None))   # 词：norm 只定义 k<100

    def test_macro_ignores_null_and_counts_n_scored(self):
        mean, n = macro([0.1, None, 0.3])
        self.assertEqual(n, 2)
        self.assertAlmostEqual(mean, 0.2)
        mean, n = macro([None, None])
        self.assertIsNone(mean)
        self.assertEqual(n, 0)

    def test_agg_block_reports_n_scored_per_metric(self):
        rows = [compute_metrics((1,), [1]), compute_metrics((), [1])]
        blk = _agg_block(rows)
        self.assertEqual(blk['n_scored'], 1)
        self.assertEqual(blk['n_scored_precision@10'], 1)


class TestRunEval(SimpleTestCase):
    def test_config_kwargs_and_criteria(self):
        c = mk('C1', ids=(1, 2))
        fs = FakeSearcher({'文本C1': [2, 5]})
        run_eval([c], fs, configs=('P1', 'P2'), determinism=False)
        self.assertEqual(len(fs.calls), 2)
        for call, ck in zip(fs.calls, (50, 200)):
            self.assertEqual(call['criteria'],
                             {'admission_year': 2025, 'exam_type': 'GK', 'candidate_type': 'WL'})
            self.assertNotIn('region', call['criteria'])    # §2.7③
            self.assertEqual(call['query'], c.raw_demand)    # §4.3 原样
            self.assertEqual(call['top_k'], 100)
            self.assertEqual(call['structured_mode'], 'filter')
            self.assertEqual(call['candidate_k'], ck)
        self.assertEqual(CONFIGS['P1']['candidate_k'], 50)
        self.assertEqual(CONFIGS['P2']['candidate_k'], 200)

    def test_error_recorded_and_others_continue(self):
        class Boom(FakeSearcher):
            def search(self, query=None, **kw):
                if query == '文本C1':
                    raise RuntimeError('milvus down')
                return super().search(query=query, **kw)
        c1, c2 = mk('C1'), mk('C2', ids=(7,))
        fs = Boom({'文本C2': [7]})
        out = run_eval([c1, c2], fs, configs=('P1',), determinism=False)
        self.assertEqual(out['errors'][0]['case_id'], 'C1')
        self.assertEqual(out['errors'][0]['error'], 'RuntimeError')
        self.assertEqual(out['per_case'][1]['P1']['hit@10'], 1)   # C2 照跑照中

    def test_known_item_disabled_by_default(self):
        c = mk('C1', ids=(1,), raw_demand='x', expected_hits='甲学院|乙专业|2025')
        fs = FakeSearcher({'x': [1]})
        out = run_eval([c], fs, configs=('P1',), determinism=False)
        self.assertFalse(out['known_item']['enabled'])
        self.assertIsNone(out['known_item']['hit@1'])
        self.assertEqual(len(fs.calls), 1)   # 默认关 ⇒ 无额外检索

    def test_determinism_identical_when_stable(self):
        c = mk('C1', ids=(1,))
        fs = FakeSearcher({'文本C1': [1, 2]})
        out = run_eval([c], fs, configs=('P1', 'P2'), determinism=True)
        self.assertTrue(out['determinism']['two_runs_identical'])
        self.assertEqual(out['determinism']['diff_cases'], [])
