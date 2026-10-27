# -*- coding: utf-8 -*-
"""M4-C2 导出字体解析单点测试。"""

import os
import time

from django.test import TestCase, override_settings
from reportlab.pdfbase import pdfmetrics

from workflow.services import ExportFonts


class ExportFontTest(TestCase):
    def setUp(self):
        ExportFonts.reset_cache()

    def tearDown(self):
        ExportFonts.reset_cache()

    @staticmethod
    def _nth_existing_candidate(n):
        """返回系统候选中第 n 个真实存在的字体路径（0 起）。"""
        hits = [p for p, _idx in ExportFonts._SYSTEM_CANDIDATES if os.path.isfile(p)]
        return hits[n] if len(hits) > n else None

    def test_resolve_returns_registered_font(self):
        """解析出的字体名必须已注册进 reportlab。"""
        name = ExportFonts.resolve_pdf_font()
        self.assertTrue(name)
        pdfmetrics.getFont(name)  # 未注册会抛 KeyError

    def test_cache_hit_does_not_reparse(self):
        """第二次调用必须命中缓存（远快于首次，避免重复解析字体文件）。"""
        first = ExportFonts.resolve_pdf_font()
        start = time.perf_counter()
        second = ExportFonts.resolve_pdf_font()
        elapsed_ms = (time.perf_counter() - start) * 1000
        self.assertEqual(first, second)
        self.assertLess(elapsed_ms, 10.0)

    def test_explicit_path_takes_priority(self):
        """显式配置的字体必须优先于候选链中更靠前的那一个。"""
        secondary = self._nth_existing_candidate(1)
        if not secondary:
            self.skipTest('本机不足 2 个可用系统字体，无法验证优先级')
        with override_settings(EXPORT_FONT_PATH=secondary):
            ExportFonts.reset_cache()
            ExportFonts.resolve_pdf_font()
            self.assertEqual(
                os.path.normcase(ExportFonts.get_last_source()),
                os.path.normcase(secondary),
            )

    @override_settings(EXPORT_FONT_ALLOW_CID_FALLBACK=True)
    def test_falls_back_to_cid_when_all_candidates_fail(self):
        """候选全不可用且允许 CID ⇒ 回退到内置 CID 字体，不得返回空。"""
        ExportFonts.reset_cache()
        name = ExportFonts.resolve_pdf_font(candidates=[('/no/such/font.ttf', 0)])
        self.assertEqual(name, ExportFonts.CID_FALLBACK_NAME)

    @override_settings(EXPORT_FONT_ALLOW_CID_FALLBACK=False)
    def test_raises_when_cid_fallback_disallowed(self):
        """候选全不可用且禁止 CID ⇒ 必须抛异常，不得静默降级。"""
        ExportFonts.reset_cache()
        with self.assertRaises(ExportFonts.ExportFontUnavailable):
            ExportFonts.resolve_pdf_font(candidates=[('/no/such/font.ttf', 0)])

    @override_settings(EXPORT_EXCEL_FONT='黑体')
    def test_excel_font_follows_settings(self):
        self.assertEqual(ExportFonts.get_excel_font_name(), '黑体')

    @override_settings(EXPORT_EXCEL_FONT='')
    def test_excel_font_defaults_when_blank(self):
        self.assertEqual(ExportFonts.get_excel_font_name(), ExportFonts.DEFAULT_EXCEL_FONT)
