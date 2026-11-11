# -*- coding: utf-8 -*-
"""prompt_snapshot（M4-4）：渲染产物基线快照/逐字节校验（先物证、后动代码）。

    python manage.py prompt_snapshot --out logs/prompt_baseline.json
    python manage.py prompt_snapshot --verify logs/prompt_baseline.json

9 个固定输入 key（见 M4-4 词 §四）：agent 工具调度 system（sid 两分支）、需求分析
system/user（2026/2027 两分支）、报告生成 system/user（IN/OP/CO 三变体）。
🔴 零 LLM 调用：只走本地渲染路径；system 字面量搬迁前经 AST 从源码提取、搬迁后经
注册表 render 取得（两路都必须产出同一字面量，由 --verify 的 sha256 把关）。
输出/校验格式：{"<key>": {"sha256": "<hex>", "len": <int>, "text": "<完整原文>"}}。
"""

import ast
import hashlib
import json
import os

from django.conf import settings
from django.core.management.base import BaseCommand

FIXED_TEXT = '想学计算机，福建，学费低'

# 固定 plan_content：3 条志愿 + 梯度分布；故意不含 student_name/exam_type_display/
# candidate_type_display/risk_preference → 覆盖回退分支（考生 id=6 的 name 为 None，
# 顺带覆盖空姓名分支）。
PLAN_CONTENT = {
    'optimal_plan': [
        {'volunteer_index': 1, 'university_name': '福州大学', 'major_name': '计算机科学与技术',
         'gradient': '冲', 'gradient_label': '冲刺', 'score': 562, 'rank': 21543},
        {'volunteer_index': 2, 'university_name': '华侨大学', 'major_name': '软件工程',
         'gradient': '稳', 'gradient_label': '稳妥', 'score': 545, 'rank': 30211},
        {'volunteer_index': 3, 'university_name': '集美大学', 'major_name': '网络工程',
         'gradient': '保', 'gradient_label': '保底', 'score': 531, 'rank': 38770},
    ],
    'gradient_distribution': {
        'rush': {'count': 1, 'percentage': 33.3},
        'stable': {'count': 1, 'percentage': 33.3},
        'safe': {'count': 1, 'percentage': 33.4},
    },
}

PREFERENCES = {
    'major_preference': [
        {'name': '计算机类', 'cat': '电子与信息大类', 'sub': '计算机类', 'lvl': 'SC',
         'pri': 1, 'conf': 0.9},
        {'name': '计算机应用技术', 'cat': '电子与信息大类', 'sub': '计算机类', 'lvl': 'EX',
         'pri': 2, 'conf': 0.7},
    ],
    'region_preference': [
        {'prv': '福建', 'cty': '福州', 'lvl': 'CI', 'pri': 1, 'rsn': '家在本地'},
    ],
    'dim_pref': {
        'school_nature': ['PU'],
        'school_level': 'JC',
        'school_category': [],
        'candidate_categories': [],
        'tuition_max': None,
        'career_goal': ['EM'],
        'special_req': [],
        'other': [],
    },
}

SNAPSHOT_PLAN_ID = 3
SNAPSHOT_STUDENT_ID = 6


def _system_literal_from_source(rel_path):
    """AST 提取 MultiModalConversation.call(messages=… role=='system' …) 的 text 字面量。"""
    src = open(os.path.join(str(settings.BASE_DIR), rel_path), encoding='utf-8').read()
    for node in ast.walk(ast.parse(src)):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if not (isinstance(f, ast.Attribute) and f.attr == 'call'
                and isinstance(f.value, ast.Name) and f.value.id == 'MultiModalConversation'):
            continue
        for kw in node.keywords:
            if kw.arg != 'messages':
                continue
            for m in kw.value.elts:
                d = {k.value: v for k, v in zip(m.keys, m.values) if isinstance(k, ast.Constant)}
                if d.get('role') and isinstance(d['role'], ast.Constant) and d['role'].value == 'system':
                    content = d['content']
                    item = content.elts[0]
                    kv = {k.value: v for k, v in zip(item.keys, item.values)}
                    return kv['text'].value
    raise RuntimeError('未从 %s 提取到 system 字面量（若已搬迁应走注册表路径）' % rel_path)


def _registry():
    try:
        import ai_analysis.prompts as prompts
        return prompts
    except ImportError:
        return None


def collect():
    from agent.function_calling import _system_prompt
    from ai_analysis.services.QwenAnalyzer import QwenDemandAnalyzer
    from ai_analysis.services.ReportGenerator import AIGCReportGenerator
    from workflow.models import Plan, Student

    out = {}
    out['agent.tool_router.system#sid=8'] = _system_prompt(8)
    out['agent.tool_router.system#sid=None'] = _system_prompt(None)

    p = _registry()
    if p is not None:                              # 搬迁后：走注册表
        out['demand.analysis.system'] = p.render('demand.analysis.system', {})
        out['report.generation.system'] = p.render('report.generation.system', {})
    else:                                          # 搬迁前：AST 从源码取字面量原文
        out['demand.analysis.system'] = _system_literal_from_source(
            os.path.join('ai_analysis', 'services', 'QwenAnalyzer.py'))
        out['report.generation.system'] = _system_literal_from_source(
            os.path.join('ai_analysis', 'services', 'ReportGenerator.py'))

    qa = QwenDemandAnalyzer()
    out['demand.analysis.user#2026'] = qa._build_prompt(FIXED_TEXT, 2026)
    out['demand.analysis.user#2027'] = qa._build_prompt(FIXED_TEXT, 2027)

    rg = AIGCReportGenerator()
    plan = Plan.objects.get(id=SNAPSHOT_PLAN_ID)
    student = Student.objects.get(id=SNAPSHOT_STUDENT_ID)
    for rt in ('IN', 'OP', 'CO'):
        out['report.generation.user#%s' % rt] = rg._build_prompt(
            plan, dict(PLAN_CONTENT), student, dict(PREFERENCES), FIXED_TEXT, rt)
    return out


class Command(BaseCommand):
    help = 'M4-4 渲染产物快照/校验（9 key sha256；零 LLM；先录基线再搬迁）'

    def add_arguments(self, parser):
        parser.add_argument('--out', default=None, help='输出基线 JSON 路径（如 logs/prompt_baseline.json）')
        parser.add_argument('--verify', default=None, help='对照基线 JSON 重算并逐 key 比对')

    def handle(self, *args, **options):
        data = collect()
        snap = {k: {"sha256": hashlib.sha256(v.encode('utf-8')).hexdigest(),
                    "len": len(v), "text": v} for k, v in data.items()}

        if options['out']:
            path = options['out']
            d = os.path.dirname(path)
            if d:
                os.makedirs(d, exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f:
                json.dump(snap, f, ensure_ascii=False, indent=2)
            self.stdout.write('已写基线 → %s（%d keys）' % (path, len(snap)))
            for k in sorted(snap):
                self.stdout.write('  %s  sha256=%s  len=%d' % (k, snap[k]['sha256'], snap[k]['len']))
            return

        if options['verify']:
            base = json.load(open(options['verify'], encoding='utf-8'))
            bad = 0
            for k in sorted(set(base) | set(snap)):
                exp = base.get(k, {}).get('sha256')
                got = snap.get(k, {}).get('sha256')
                if exp is None:
                    self.stdout.write('EXTRA %s（基线无此 key）' % k); bad += 1; continue
                if got is None:
                    self.stdout.write('MISS  %s（本次未产出）' % k); bad += 1; continue
                if exp == got:
                    self.stdout.write('MATCH %s  sha256=%s  len=%d' % (k, got, base[k]['len']))
                else:
                    self.stdout.write('DIFF  %s  exp=%s… got=%s…（len %s→%s）' % (
                        k, exp[:12], got[:12], base[k]['len'], snap[k]['len']))
                    bad += 1
            self.stdout.write('verify 结论：%d/%d MATCH，DIFF=%d' % (
                len(snap) - bad if bad == 0 else sum(1 for k in base if base[k]['sha256'] == snap.get(k, {}).get('sha256')),
                len(base), bad))
            raise SystemExit(0 if bad == 0 else 1)

        self.stderr.write('需 --out 或 --verify 之一')
        raise SystemExit(2)