# -*- coding: utf-8 -*-
"""M4-B5：报告亮点必须来自结构化段，且不得是正文子串。"""

from types import SimpleNamespace

from django.test import TestCase

from ai_analysis.services.ReportGenerator import AIGCReportGenerator as ReportGenerator


def _plan():
    return SimpleNamespace(id=1, name='测试方案', type='AI')


BODY = (
    "本方案为考生匹配了 12 个志愿。\n"
    "冲刺档包含 2 所院校，具备一定优势。\n"
    "稳妥档覆盖 5 所，特色专业匹配度高。\n"
    "保底档 5 所，值得作为最后防线。\n"
)


class ReportHighlightTest(TestCase):
    # 🔴 M4-D1（2026-10-29）：本类用 TestCase 而非 SimpleTestCase。
    # setUp 构造的 ReportGenerator 会经 QwenAnalyzer._load_real_data 查 MajorCatalog，
    # SimpleTestCase 禁查库 ⇒ 结果取决于 Redis 缓存是否恰好有非空值（24h TTL 才失效，不可自愈）。
    def setUp(self):
        self.gen = ReportGenerator()

    def _parse(self, text):
        return self.gen._parse_response(text, _plan(), 'IN')

    def test_section_is_parsed(self):
        """T1 有【亮点】段 ⇒ 逐条解析，source=section。"""
        text = BODY + "\n【亮点】\n1. 冲刺档覆盖与位次匹配\n2. 地域偏好满足度 100%\n3. 保底档冗余充足\n"
        data = self._parse(text)
        self.assertEqual(len(data['highlights']), 3)
        self.assertEqual(data['highlights'][0], '冲刺档覆盖与位次匹配')

    def test_no_section_yields_empty_not_substring(self):
        """T2 无【亮点】段 ⇒ 亮点为空，且绝不回退成正文子串（D5 的机械判据）。"""
        data = self._parse(BODY)
        self.assertEqual(data['highlights'], [])
        norm_body = ''.join(BODY.split())
        for h in data['highlights']:
            self.assertNotIn(''.join(h.split()), norm_body)

    def test_section_item_copied_from_body_is_stripped(self):
        """T3 【亮点】段内若整条照抄正文 ⇒ 被剔除。"""
        text = BODY + "\n【亮点】\n1. 冲刺档包含 2 所院校，具备一定优势。\n2. 独立结论：稳妥档冗余高于同档均值\n"
        data = self._parse(text)
        self.assertEqual(len(data['highlights']), 1)
        self.assertIn('稳妥档冗余高于同档均值', data['highlights'][0])

    def test_mixed_prefixes_are_cleaned(self):
        """T4 编号/符号前缀混排 ⇒ 清洗掉前缀。"""
        text = BODY + "\n【亮点】\n1. 甲结论\n- 乙结论\n• 丙结论\n3、丁结论\n"
        data = self._parse(text)
        self.assertEqual(data['highlights'], ['甲结论', '乙结论', '丙结论', '丁结论'])

    def test_capped_at_five(self):
        """T5 超过 5 条 ⇒ 截断为 5。"""
        lines = '\n'.join('%d. 结论%d号' % (i, i) for i in range(1, 9))
        data = self._parse(BODY + "\n【亮点】\n" + lines)
        self.assertEqual(len(data['highlights']), 5)
        self.assertEqual(data['highlights'][-1], '结论5号')

    def test_content_excludes_highlight_section(self):
        """T6 正文不含【亮点】段，只由 highlights 渲染一次（D5 的展示层判据）。"""
        text = BODY + "\n【亮点】\n1. 冲刺档覆盖与位次匹配\n2. 地域偏好满足度 100%\n3. 保底档冗余充足\n"
        data = self._parse(text)
        self.assertEqual(len(data['highlights']), 3)
        self.assertNotIn('【亮点】', data['content'])
        self.assertNotIn('保底档冗余充足', data['content'])
        self.assertIn('冲刺档包含 2 所院校', data['content'])   # 正文主体不能被一起吃掉

    def test_section_strip_keeps_following_section(self):
        """T7 【亮点】段后还有【建议】段 ⇒ 只删亮点段，其后原样保留。"""
        text = BODY + "\n【亮点】\n1. 甲结论\n\n【建议】\n请优先关注调剂规则。"
        data = self._parse(text)
        self.assertNotIn('【亮点】', data['content'])
        self.assertNotIn('甲结论', data['content'])
        self.assertIn('【建议】', data['content'])
        self.assertIn('请优先关注调剂规则', data['content'])
