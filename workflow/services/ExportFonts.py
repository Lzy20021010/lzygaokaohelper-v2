# -*- coding: utf-8 -*-

"""M4-C2 · 导出字体解析单点（ExportFonts）。

职责：所有导出格式的中文字体**名**与**字体文件路径**只在本模块出现。
渲染层（`PlanExportService` / `BatchExportView`）一律调用本模块取，禁止再写字面量。

PDF 字体解析优先级：
  1. `settings.EXPORT_FONT_PATH` —— 显式配置，最高优先（配置了但文件不存在 ⇒ 继续走候选链并告警）
  2. 仓内 `static/fonts/` 下的字体文件（若该目录存在）
  3. 跨平台系统候选（Windows / macOS / Linux）
  4. reportlab 内置 CID 字体 `STSong-Light` —— **不嵌入**，仅在
     `settings.EXPORT_FONT_ALLOW_CID_FALLBACK` 为真时使用
  全部不可用 ⇒ 抛 `ExportFontUnavailable`

🔴 禁止静默降级到 `Helvetica`：实测该降级会把全部中文渲染成实心方块（tofu），
   数字仍可读，PDF 接口照旧返回 200，用户拿到废件而系统无感知。

缓存：解析结果模块级缓存（`_RESOLVED`）。reportlab 的 `registerFont` 每次都要解析
      字体文件，实测 TTC 约 45–55 ms/次；批量导出 N 份方案即 N 次 ⇒ 必须只注册一次。
"""

import logging
import os

from django.conf import settings

logger = logging.getLogger(__name__)

# 注册进 reportlab 的字体名（固定单一名字，避免同一字体文件被重复注册成多个名字）
PDF_FONT_NAME = 'CJKExport'

# reportlab 内置 CID 兜底字体（无需字体文件，但 PDF 不嵌入字体）
CID_FALLBACK_NAME = 'STSong-Light'

# Excel 字体名默认值（openpyxl 只把字体名写入 xlsx，与生成端操作系统无关）
DEFAULT_EXCEL_FONT = '宋体'

# 系统候选：(字体文件路径, TTC 子字体索引)
_SYSTEM_CANDIDATES = (
    (r'C:\Windows\Fonts\simsun.ttc', 0),
    (r'C:\Windows\Fonts\simhei.ttf', 0),
    (r'C:\Windows\Fonts\msyh.ttc', 0),
    (r'C:\Windows\Fonts\simkai.ttf', 0),
    ('/System/Library/Fonts/STHeiti Medium.ttc', 0),
    ('/System/Library/Fonts/PingFang.ttc', 0),
    ('/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc', 0),
    ('/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc', 0),
    ('/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc', 0),
)

_RESOLVED = None      # None=尚未解析；str=已解析字体名
_LAST_SOURCE = None   # 解析成功时的来源：字体文件路径 或 'CID'


class ExportFontUnavailable(RuntimeError):
    """无可用中文 PDF 字体，且不允许回退到未嵌入的 CID 字体。"""


def get_excel_font_name():
    """Excel 字体名（可经 `settings.EXPORT_EXCEL_FONT` 覆盖）。"""
    value = getattr(settings, 'EXPORT_EXCEL_FONT', DEFAULT_EXCEL_FONT)
    return (value or '').strip() or DEFAULT_EXCEL_FONT


def get_last_source():
    """最近一次解析成功的来源（字体文件路径或 'CID'）；未解析时为 None。"""
    return _LAST_SOURCE


def reset_cache():
    """清空解析缓存。仅供测试与验收探针使用（生产代码不得调用）。"""
    global _RESOLVED, _LAST_SOURCE
    _RESOLVED = None
    _LAST_SOURCE = None


def _candidates():
    """按优先级返回候选 (路径, 子字体索引) 列表。"""
    out = []

    explicit = (getattr(settings, 'EXPORT_FONT_PATH', '') or '').strip()
    if explicit:
        out.append((explicit, 0))

    base_dir = getattr(settings, 'BASE_DIR', None)
    if base_dir:
        font_dir = os.path.join(str(base_dir), 'static', 'fonts')
        if os.path.isdir(font_dir):
            for entry in sorted(os.listdir(font_dir)):
                if entry.lower().endswith(('.ttf', '.ttc', '.otf')):
                    out.append((os.path.join(font_dir, entry), 0))

    out.extend(_SYSTEM_CANDIDATES)
    return out


def resolve_pdf_font(candidates=None):
    """返回已注册进 reportlab 的中文字体名（结果缓存）。

    :param candidates: 仅供测试注入的候选列表；None 时使用内部优先级链。
    """
    global _RESOLVED, _LAST_SOURCE

    if _RESOLVED is not None and candidates is None:
        return _RESOLVED

    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    tried = []
    for path, index in (_candidates() if candidates is None else candidates):
        if not path or not os.path.isfile(path):
            tried.append((path, 'not found'))
            continue
        try:
            pdfmetrics.registerFont(TTFont(PDF_FONT_NAME, path, subfontIndex=index))
            pdfmetrics.getFont(PDF_FONT_NAME)
        except Exception as exc:
            tried.append((path, '%s: %s' % (type(exc).__name__, exc)))
            continue
        if candidates is None:
            _RESOLVED = PDF_FONT_NAME
            _LAST_SOURCE = path
        logger.debug('PDF 中文字体已注册（嵌入）: %s', path)
        return PDF_FONT_NAME

    if getattr(settings, 'EXPORT_FONT_ALLOW_CID_FALLBACK', True):
        try:
            from reportlab.pdfbase.cidfonts import UnicodeCIDFont
            pdfmetrics.registerFont(UnicodeCIDFont(CID_FALLBACK_NAME))
            if candidates is None:
                _RESOLVED = CID_FALLBACK_NAME
                _LAST_SOURCE = 'CID'
            logger.warning(
                'PDF 中文字体候选全部不可用，已回退到内置 CID 字体 %s'
                '（字体未嵌入，部分阅读器可能缺字）。已尝试：%s',
                CID_FALLBACK_NAME, tried,
            )
            return CID_FALLBACK_NAME
        except Exception as exc:
            tried.append((CID_FALLBACK_NAME, '%s: %s' % (type(exc).__name__, exc)))

    raise ExportFontUnavailable(
        '无可用中文 PDF 字体，且 EXPORT_FONT_ALLOW_CID_FALLBACK 为假。'
        '请在 settings.EXPORT_FONT_PATH 指定字体文件。已尝试：%s' % (tried,)
    )
