# -*- coding: utf-8 -*-
"""M4-C2 导出字体去硬编码 —— 验收探针（PM 侧，只读，不写库、不落文件）。

跑法（后端仓根）：
  /d/ProgramData/anaconda3/envs/gaokao_v2_env/python.exe manage.py shell -c "$(cat testscripts/ExportFontProbe.py)"

判据分两层：
  A0-A4 门禁（源码层 + 配置层）—— 任一不过即 ABORT，B 层不执行；
  B1-B7 行为层 —— 只有 A 全过才跑。

改动落地前跑 ⇒ A 应 BLOCK、B 不执行。这证明探针不是恒 PASS/恒 FAIL。
"""
import os
import sys
import time

from django.conf import settings

BASE = str(getattr(settings, 'BASE_DIR', '') or '')
SVC = os.path.join(BASE, 'workflow', 'services', 'PlanExportService.py')
BEV = os.path.join(BASE, 'workflow', 'views', 'BatchExportView.py')

_results = []


def rec(code, ok, msg, gate=False):
    tag = 'PASS' if ok else ('GATE-BLOCK' if gate else 'FAIL')
    _results.append((code, tag))
    print('[%-10s] %-4s %s' % (tag, code, msg))
    return ok


def read(path):
    with open(path, 'r', encoding='utf-8') as fh:
        return fh.read()


print('=' * 78)
print('M4-C2 导出字体去硬编码 · 验收探针   BASE=%s' % BASE)
print('=' * 78)

# ---------------- A 门禁层 ----------------
print('\n--- A 门禁层（源码 + 配置）---')

ef_mod = None
try:
    from workflow.services import ExportFonts as ef_mod
    a0 = True
    m0 = 'workflow/services/ExportFonts.py 可导入'
except Exception as exc:
    a0 = False
    m0 = '不可导入 %s: %s' % (type(exc).__name__, exc)
rec('A0', a0, m0, gate=True)

if not os.path.isfile(SVC):
    rec('A1', False, 'PlanExportService.py 路径不存在: %s' % SVC, gate=True)
    src_svc = ''
else:
    src_svc = read(SVC)
    hits = []
    if 'Windows\\Fonts' in src_svc or 'Windows\\\\Fonts' in src_svc:
        hits.append('Windows\\Fonts 路径字面量')
    if 'simsun' in src_svc.lower():
        hits.append('simsun 字面量')
    if "'Helvetica'" in src_svc:
        hits.append("'Helvetica' 降级")
    rec('A1', not hits,
        'PlanExportService.py 无字体路径/降级字面量' if not hits
        else '仍残留：%s' % '、'.join(hits), gate=True)

cfg = [n for n in ('EXPORT_FONT_PATH', 'EXPORT_FONT_ALLOW_CID_FALLBACK', 'EXPORT_EXCEL_FONT')
       if hasattr(settings, n)]
rec('A2', len(cfg) == 3,
    'settings 三项齐备' if len(cfg) == 3 else '缺失配置项：%s' % (set(
        ('EXPORT_FONT_PATH', 'EXPORT_FONT_ALLOW_CID_FALLBACK', 'EXPORT_EXCEL_FONT')) - set(cfg)), gate=True)

if os.path.isfile(BEV):
    src_bev = read(BEV)
    n_bev = src_bev.count("Font(name='宋体'") + src_bev.count('Font(name="宋体"')
else:
    src_bev = ''
    n_bev = -1
rec('A3', n_bev == 0,
    'BatchExportView.py 无 Font(name=宋体) 字面量' if n_bev == 0
    else 'BatchExportView.py 残留 %d 处' % n_bev, gate=True)

n_svc_x = src_svc.count("Font(name='宋体'") + src_svc.count('Font(name="宋体"')
rec('A4', n_svc_x == 0,
    'PlanExportService.py 无 Font(name=宋体) 字面量' if n_svc_x == 0
    else 'PlanExportService.py 残留 %d 处' % n_svc_x, gate=True)

gate_failed = [c for c, t in _results if t != 'PASS']
if gate_failed:
    print('\n' + '=' * 78)
    print('ABORT：门禁未过（%s），B 层行为判据不执行。' % ', '.join(gate_failed))
    print('说明：本探针只读源码与配置，未写库、未落文件。')
    print('=' * 78)
    sys.exit(2)

# ---------------- B 行为层 ----------------
print('\n--- B 行为层 ---')

from reportlab.pdfbase import pdfmetrics

EF = ef_mod
_orig_path = getattr(settings, 'EXPORT_FONT_PATH', '')

try:
    # B1 基本解析
    EF.reset_cache()
    t0 = time.perf_counter()
    name1 = EF.resolve_pdf_font()
    cost1 = (time.perf_counter() - t0) * 1000
    src1 = EF.get_last_source()
    try:
        pdfmetrics.getFont(name1)
        reg_ok = True
    except Exception as exc:
        reg_ok = False
    rec('B1', bool(name1) and reg_ok and bool(src1),
        'resolve=%r source=%r 首次耗时=%.1fms 已注册=%s' % (name1, src1, cost1, reg_ok))

    # B2 缓存生效（第二次不得重新解析字体文件）
    t0 = time.perf_counter()
    name2 = EF.resolve_pdf_font()
    cost2 = (time.perf_counter() - t0) * 1000
    rec('B2', name2 == name1 and cost2 < 10.0,
        '第二次耗时=%.2fms（判据 <10ms，首次 %.1fms；命中缓存=%s）'
        % (cost2, cost1, name2 == name1))

    # B6 真实渲染：中文必须可提取（这是「不是废件」的硬判据）
    try:
        from pypdf import PdfReader
        pypdf_ok = True
    except ImportError:
        pypdf_ok = False
    if pypdf_ok:
        from io import BytesIO
        from workflow.models import Plan
        from workflow.services import PlanExportService as PES

        plan = None
        for pk in (13, 14):
            plan = Plan.objects.filter(pk=pk).first()
            if plan:
                break
        if plan is None:
            plan = Plan.objects.filter(content__isnull=False).order_by('id').first()
        data, ctype = PES.render_pdf(plan, {'content': '探针中文校验：志愿方案分析报告'})
        text = PdfReader(BytesIO(data)).pages[0].extract_text() or ''
        rec('B6', ('志愿方案分析报告' in text) and ctype == 'application/pdf',
            'plan_id=%s PDF=%dB ctype=%s 提取含中文=%s | 前30字=%r'
            % (plan.id, len(data), ctype, '志愿方案分析报告' in text, text[:30]))
    else:
        rec('B6', False, 'pypdf 不可用，无法机械判定 PDF 中文可提取（记录为未验证）')

    # B3 显式配置优先
    explicit = r'C:\Windows\Fonts\simhei.ttf'
    if os.path.isfile(explicit):
        settings.EXPORT_FONT_PATH = explicit
        EF.reset_cache()
        EF.resolve_pdf_font()
        src3 = EF.get_last_source()
        rec('B3', os.path.normcase(str(src3)) == os.path.normcase(explicit),
            'EXPORT_FONT_PATH=%s ⇒ source=%r' % (os.path.basename(explicit), src3))
    else:
        rec('B3', False, '测试字体不存在：%s' % explicit)

    # B4 候选全不可用 + 允许 CID ⇒ 回退且可读
    settings.EXPORT_FONT_PATH = ''
    settings.EXPORT_FONT_ALLOW_CID_FALLBACK = True
    EF.reset_cache()
    name4 = EF.resolve_pdf_font(candidates=[('/no/such/font_%d.ttf' % id(object()), 0)])
    rec('B4', name4 == EF.CID_FALLBACK_NAME,
        '全候选失效 ⇒ %r（期望 %r）' % (name4, EF.CID_FALLBACK_NAME))

    # B5 候选全不可用 + 禁 CID ⇒ 必须抛异常（不得静默降级）
    settings.EXPORT_FONT_ALLOW_CID_FALLBACK = False
    EF.reset_cache()
    try:
        EF.resolve_pdf_font(candidates=[('/no/such/font_b5.ttf', 0)])
        rec('B5', False, '预期抛 ExportFontUnavailable，但静默返回了字体名')
    except EF.ExportFontUnavailable:
        rec('B5', True, '正确抛 ExportFontUnavailable（不再静默降级 Helvetica）')
    except Exception as exc:
        rec('B5', False, '抛了非预期异常 %s: %s' % (type(exc).__name__, exc))

    # B7 Excel 字体名来自配置
    settings.EXPORT_EXCEL_FONT = '探针字体名'
    got7 = EF.get_excel_font_name()
    rec('B7', got7 == '探针字体名', 'get_excel_font_name()=%r（跟随 settings）' % got7)

finally:
    settings.EXPORT_FONT_PATH = _orig_path
    try:
        settings.EXPORT_FONT_ALLOW_CID_FALLBACK = True
        settings.EXPORT_EXCEL_FONT = '宋体'
    except Exception:
        pass
    try:
        EF.reset_cache()
    except Exception:
        pass

print('\n' + '=' * 78)
passed = sum(1 for _, t in _results if t == 'PASS')
failed = [c for c, t in _results if t == 'FAIL']
print('汇总：%d/%d PASS%s' % (passed, len(_results),
                            '' if not failed else '，FAIL: %s' % ', '.join(failed)))
print('探针只读，已恢复 settings 并清空字体缓存。')
print('=' * 78)
