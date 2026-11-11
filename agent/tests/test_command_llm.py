# -*- coding: utf-8 -*-
"""W17-3 · 指令 LLM 解析的离线判据（全程 mock，不调真 LLM、不烧账 B）。"""
from unittest.mock import patch

from django.test import TestCase

from agent.command import parse_command, parse_command_auto
from agent.command_actions import (AGENT_OPS, MAX_ACTIONS, _resolve_plan_rows,
                                   normalize_actions)


class NormalizeActionsTests(TestCase):
    def test_drop_unknown_op(self):
        actions, notes = normalize_actions([{'op': 'drop_database'}, {'op': 'dedupe'}], 1)
        self.assertEqual([a['op'] for a in actions], ['dedupe'])
        self.assertTrue(any('未知动作' in n for n in notes))

    def test_cap_max_actions(self):
        raw = [{'op': 'dedupe'} for _ in range(MAX_ACTIONS + 5)]
        actions, _ = normalize_actions(raw, 1)
        self.assertEqual(len(actions), MAX_ACTIONS)

    def test_keep_rows_requires_where(self):
        actions, notes = normalize_actions([{'op': 'keep_rows', 'where': {}}], 1)
        self.assertEqual(actions, [])
        self.assertTrue(any('缺少筛选条件' in n for n in notes))

    def test_import_plan_rejects_foreign_plan(self):
        actions, notes = normalize_actions([{'op': 'import_plan', 'plan_id': 999999}], 1)
        self.assertEqual(actions, [])
        self.assertTrue(any('无效或越权' in n or '不属当前考生' in n for n in notes))

    def test_limit_clamped(self):
        actions, _ = normalize_actions(
            [{'op': 'remove_rows', 'where': {'bands': ['pillow']}, 'limit': 999}], 1)
        self.assertEqual(actions[0]['limit'], 40)

    def test_bad_band_rejected(self):
        actions, _ = normalize_actions([{'op': 'keep_band', 'band': '乱写', 'count': 2}], 1)
        self.assertEqual(actions, [])

    def test_band_cn_tolerated(self):
        actions, _ = normalize_actions([{'op': 'keep_band', 'band': '冲', 'count': 2}], 1)
        self.assertEqual(actions[0]['band'], 'rush')


class FallbackTests(TestCase):
    def test_llm_unavailable_falls_back_to_rule(self):
        from agent.llm import LLMUnavailable
        with patch('agent.llm.call_with_tools', side_effect=LLMUnavailable('no key')):
            result = parse_command_auto('清空志愿表', 1, 5)
        self.assertEqual(result['source'], 'rule')
        self.assertIn('clear_all', [a['op'] for a in result['actions']])

    def test_rule_clear_all(self):
        result = parse_command('清空志愿表', 1, 5)
        self.assertIn('clear_all', [a['op'] for a in result['actions']])
        self.assertTrue(result['need_confirm'])

    def test_rule_truncate(self):
        result = parse_command('只保留前 30 行', 1, 40)
        ops = [a['op'] for a in result['actions']]
        self.assertIn('truncate', ops)

    def test_ops_closed_set_size(self):
        self.assertEqual(len(AGENT_OPS), 11)
