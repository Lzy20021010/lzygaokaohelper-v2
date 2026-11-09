# -*- coding: utf-8 -*-
"""W14-4 · 全局指令解析：自然语言 → 前端动作列表。

🔴 只读：不创建 Plan、不 PATCH、不动 StudentProgress、不写任何表。
🔴 不调 LLM：本版为纯规则解析（账 B 零消耗）。LLM 兜底属后续扩展，不在本笔。
🔴 撤销粒度＝整条指令：前端按 `actions` 一次性应用并压一帧快照，后端不提供 undo。
"""
import re

from workflow.models import Plan

BAND_MAP = {
    '冲': 'rush',
    '稳': 'stable',
    '保底': 'safe',
    '保': 'safe',
    '垫': 'pillow',
    '垫底': 'pillow',
}
BAND_TEXT = {'rush': '冲', 'stable': '稳', 'safe': '保', 'pillow': '垫'}

RE_PLAN_NAME = re.compile(r'(工作台-ID:\d+-\d+-\d+)')
RE_PLAN_FINAL = re.compile(r'终稿')
RE_PLAN_LATEST = re.compile(r'最近(?:一次)?(?:的)?方案')
RE_IMPORT = re.compile(r'导入')
RE_MOVE_TOP = re.compile(r'上移到\s*前\s*(\d+)')
RE_KEEP_BAND = re.compile(r'(保底|垫底|冲|稳|保)(?:院校?|志愿)?[^\d]{0,8}(?:保留|留)\s*(\d+)\s*[所个条]?')
RE_TUITION = re.compile(r'学费[^\d]{0,8}(\d+)')
RE_TUITION_LIMIT = re.compile(r'学费(?:超限|超标|超出上限|超上限|超了)')
RE_SORT = re.compile(r'梯度(?:重排|排序|排列|排)')
RE_MAJOR_CATS = ('计算机', '电子', '信息', '通信', '自动化', '集成电路', '机械', '土木', '财经', '医药', '护理', '教育', '艺术', '旅游', '交通')


def _resolve_plan(text, student_id):
    """解析方案指代。🔴 检索范围恒为当前考生（跨考生须显式写考生标识，本版不支持）。"""
    qs = Plan.objects.filter(student_id=student_id)
    m = RE_PLAN_NAME.search(text)
    if m:
        plan = qs.filter(name=m.group(1)).order_by('-created_at').first()
        return plan, m.group(1)
    if RE_PLAN_FINAL.search(text):
        plan = qs.filter(is_final=True).order_by('-created_at').first()
        return plan, '当前终稿'
    if RE_PLAN_LATEST.search(text):
        plan = qs.order_by('-created_at').first()
        return plan, '最近一次方案'
    return None, None


def _match_keywords(text):
    hit = [k for k in RE_MAJOR_CATS if k in text]
    return hit[:3]


def parse_command(text, student_id, current_count=0):
    """返回 {source, reply, need_confirm, confirm_text, actions}。"""
    actions = []
    notes = []

    # 1. 导入方案
    if RE_IMPORT.search(text) or RE_PLAN_NAME.search(text) or RE_PLAN_LATEST.search(text) or RE_PLAN_FINAL.search(text):
        plan, label = _resolve_plan(text, student_id)
        if plan is None:
            notes.append('未找到可导入的方案（限当前考生）')
        else:
            rows = (plan.content or {}).get('optimal_plan') or []
            if not rows:
                notes.append('方案「%s」无可导入的志愿行' % plan.name)
            else:
                actions.append({
                    'op': 'import_plan',
                    'plan_id': plan.pk,
                    'plan_name': plan.name,
                    'row_count': len(rows),
                    'rows': rows,
                })
                notes.append('导入方案「%s」(%d 行)' % (plan.name, len(rows)))

    # 2. 上移到前 N
    m = RE_MOVE_TOP.search(text)
    if m:
        kws = _match_keywords(text)
        limit = int(m.group(1))
        if not kws:
            notes.append('识别到「上移到前 %d」但未识别专业关键词，未生成动作' % limit)
        elif limit <= 0 or limit > 40:
            notes.append('上移目标位次 %d 超出 1–40，未生成动作' % limit)
        else:
            actions.append({'op': 'move_top', 'field': 'major_name', 'keywords': kws, 'limit': limit})
            notes.append('%s 相关专业上移至前 %d' % ('/'.join(kws), limit))

    # 3. 某档保留 N
    for token, num in RE_KEEP_BAND.findall(text):
        band = BAND_MAP.get(token)
        if not band:
            continue
        keep = int(num)
        if keep < 0 or keep > 40:
            continue
        actions.append({'op': 'keep_band', 'band': band, 'count': keep})
        notes.append('%s档保留 %d' % (BAND_TEXT.get(band, token), keep))

    # 4. 学费上限剔除
    tuition_hit = False
    for num in RE_TUITION.findall(text):
        amount = int(num)
        if amount <= 0:
            continue
        actions.append({'op': 'filter_tuition', 'max': amount})
        notes.append('剔除学费超过 %d 的行' % amount)
        tuition_hit = True
    # 4b. 「剔除学费超限」未带数字 ⇒ 取考生档案的上限（只读查询，不写库）
    if not tuition_hit and RE_TUITION_LIMIT.search(text):
        from workflow.models import StudentProfile
        prefs = (StudentProfile.objects.filter(student_id=student_id)
                 .values_list('preferences', flat=True).first() or {})
        limit = (prefs.get('constraint_req') or {}).get('tuition_max')
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            limit = None
        if limit:
            actions.append({'op': 'filter_tuition', 'max': limit})
            notes.append('剔除学费超过 %d 的行（取自考生档案上限）' % limit)
        else:
            notes.append('未识别学费上限，且考生档案未设学费上限，未生成动作')

    # 5. 梯度重排
    if RE_SORT.search(text):
        actions.append({'op': 'sort_by_band'})
        notes.append('按梯度重排')

    has_import = any(a['op'] == 'import_plan' for a in actions)
    need_confirm = bool(has_import and int(current_count or 0) > 0)
    confirm_text = ''
    if need_confirm:
        confirm_text = '当前编辑区已有 %d 行，导入将覆盖该编辑区。继续请确认「覆盖」，取消则不动。' % int(current_count)

    if not actions:
        reply = '未识别到可执行动作。可试试：导入某方案 / 把计算机类上移到前 6 / 保底保留 2 个 / 剔除学费超过 8000 / 按梯度重排。'
    else:
        reply = '识别到 %d 个动作：%s' % (len(actions), ' → '.join(notes))

    return {
        'source': 'rule',
        'reply': reply,
        'need_confirm': need_confirm,
        'confirm_text': confirm_text,
        'actions': actions,
    }
