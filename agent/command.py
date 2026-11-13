# -*- coding: utf-8 -*-
"""W14-4 · 全局指令解析：自然语言 → 前端动作列表。

🔴 只读：不创建 Plan、不 PATCH、不动 StudentProgress、不写任何表。
🔴 主路径为 LLM 意图解析（W17-3）：parse_command_auto() 先走 agent.llm.call_with_tools；
   LLM 不可用 / 未产出动作 ⇒ 降级本文件的规则解析 parse_command()（source='rule'）。
🔴 规则解析不废弃：它是 LLM 故障时的可用性保障，且须覆盖高频指令（含「清空志愿表」）。
🔴 撤销粒度＝整条指令：前端按 `actions` 一次性应用并压一帧快照，后端不提供 undo。
"""
import logging
import re

from workflow.models import Plan

logger = logging.getLogger(__name__)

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
# 🔴 末尾的「志愿|表|行」是**必需**的（不要写成可选）：否则「清空条件」「清除筛选」会被误判为危险动作 clear_all
RE_CLEAR = re.compile(r'(?:清空|清掉|清除|删光|删除全部|去掉全部|全部删|都删)[^，。;；]{0,6}?(?:志愿|表|行)')
RE_TRUNCATE = re.compile(r'(?:只|仅)?保留前\s*(\d+)\s*[行条个]')
RE_DEDUPE = re.compile(r'去重|重复的?(?:志愿|行|院校)')
RE_REMOVE_MAJOR = re.compile(r'(?:删除|删掉|去掉|移除)[^，。;；]{0,10}?(计算机|电子|信息|通信|自动化|集成电路|机械|土木|财经|医药|护理|教育|艺术|旅游|交通)[^，。;；]{0,6}(?:类|专业)?')
RE_MAJOR_CATS = ('计算机', '电子', '信息', '通信', '自动化', '集成电路', '机械', '土木', '财经', '医药', '护理', '教育', '艺术', '旅游', '交通')
# 「没有/为空 + 录取数据」两种语序都要认：无数据的志愿 / 录取数据为空的志愿
RE_NO_PREV = re.compile(
    r'(?:删除|删掉|去掉|移除|清掉|清除|清空)[^，。;；]{0,14}?'
    r'(?:录取数据|录取分|投档数据|历史数据|数据)'
    r'[^，。;；]{0,4}?(?:为空|是空|缺失|没有|无)'
    r'|(?:删除|删掉|去掉|移除|清掉|清除|清空)[^，。;；]{0,14}?(?:没有|无|缺少)'
    r'[^，。;；]{0,8}?(?:录取数据|录取分|投档数据|历史数据|数据)')
RE_KEEP_PREV = re.compile(
    r'(?:只)?保留[^，。;；]{0,14}?(?:有|含)[^，。;；]{0,8}?'
    r'(?:录取数据|录取分|投档数据|历史数据|数据)')
RE_YEAR = re.compile(r'(20\d{2})\s*年')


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


def _apply_year_guard(actions, notes, text, data_year):
    """指令写明年份且与表中录取数据年份不符 ⇒ 丢弃所有带 prev_data 的动作。

    表中「{Y-1} 年录取数据」的 Y 由前端上送 data_year 指定；data_year 缺失不校验（不误伤）。
    """
    m = RE_YEAR.search(text)
    if not m or not data_year:
        return actions, notes
    ref_year = int(data_year) - 1
    want_year = int(m.group(1))
    if want_year == ref_year:
        return actions, notes
    kept = [a for a in actions if 'prev_data' not in (a.get('where') or {})]
    if len(kept) == len(actions):
        return actions, notes
    return kept, list(notes) + [
        '表中录取数据为 %d 年，与指令中的 %d 年不符，未执行' % (ref_year, want_year)]


def _match_keywords(text):
    hit = [k for k in RE_MAJOR_CATS if k in text]
    return hit[:3]


def parse_command(text, student_id, current_count=0, data_year=None):
    """返回 {source, reply, need_confirm, confirm_text, actions}。"""
    actions = []
    notes = []
    # 按「上一年录取数据有无」筛选：同时抑制 RE_CLEAR 误判（「清掉没有数据的志愿」）
    no_prev_hit = bool(RE_NO_PREV.search(text) or RE_KEEP_PREV.search(text))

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
        limit = (prefs.get('dim_pref') or {}).get('tuition_max')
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

    # 6. 清空志愿表（W17-3：用户明确提出的高频缺口，规则降级路径必须能接）
    # 🔴 命中「按录取数据有无筛选」时不走 clear_all：否则「清掉没有数据的志愿」会被当整表清空
    if RE_CLEAR.search(text) and not no_prev_hit:
        actions.append({'op': 'clear_all'})
        notes.append('清空志愿表')

    # 6b. 删除「上一年录取数据为空」的行 / 只保留「有上一年录取数据」的行
    if no_prev_hit:
        if RE_NO_PREV.search(text):
            actions.append({'op': 'remove_rows', 'where': {'prev_data': 'missing'}})
            notes.append('删除录取数据为空的行')
        elif RE_KEEP_PREV.search(text):
            actions.append({'op': 'keep_rows', 'where': {'prev_data': 'present'}})
            notes.append('只保留有录取数据的行')

    # 7. 只保留前 N 行
    for num in RE_TRUNCATE.findall(text):
        count = int(num)
        if 0 <= count <= 40:
            actions.append({'op': 'truncate', 'count': count})
            notes.append('只保留前 %d 行' % count)

    # 8. 去重
    if RE_DEDUPE.search(text):
        actions.append({'op': 'dedupe'})
        notes.append('按院校+专业去重')

    # 9. 按专业关键词删除
    rm_kws = list(dict.fromkeys(m.group(1) for m in RE_REMOVE_MAJOR.finditer(text)))
    if rm_kws:
        actions.append({'op': 'remove_rows',
                        'where': {'major_keywords': rm_kws[:5]}})
        notes.append('删除 %s 相关行' % '/'.join(rm_kws[:5]))

    actions, notes = _apply_year_guard(actions, notes, text, data_year)

    has_import = any(a['op'] == 'import_plan' for a in actions)
    has_clear = any(a['op'] == 'clear_all' for a in actions)
    need_confirm = bool((has_import or has_clear) and int(current_count or 0) > 0)
    confirm_text = ''
    if need_confirm:
        if has_clear:
            confirm_text = ('当前编辑区已有 %d 行，清空后无法从库中恢复（仅本页可回退）。'
                            '继续请确认「清空」，取消则不动。' % int(current_count))
        else:
            confirm_text = ('当前编辑区已有 %d 行，导入将覆盖该编辑区。'
                            '继续请确认「覆盖」，取消则不动。' % int(current_count))

    if not actions:
        reply = ('未执行：%s' % '；'.join(notes)) if notes else (
            '未识别到可执行动作。可试试：清空志愿表 / 只保留前 30 行 / 按院校+专业去重 / '
            '删除计算机类 / 把计算机类上移到前 6 / 保底保留 2 个 / '
            '剔除学费超过 8000 / 按梯度重排 / 导入最近一次方案 / '
            '删除没有上一年录取数据的志愿。')
    else:
        reply = '识别到 %d 个动作：%s' % (len(actions), ' → '.join(notes))

    return {
        'source': 'rule',
        'reply': reply,
        'need_confirm': need_confirm,
        'confirm_text': confirm_text,
        'actions': actions,
    }

# ===== W17-3 · LLM 主路径 =====

_COMMAND_SYSTEM_PROMPT = """你是高考志愿表编辑指令解析器。把用户的自然语言指令转换为工具调用。

可选动作（只用这些，不得自创）：
- import_plan(plan_id)：导入指定方案
- clear_all()：清空志愿表
- remove_rows(where, order_by, limit)：删除匹配行
- keep_rows(where, limit)：只保留匹配行
- move_top(where, limit)：匹配行上移到最前
- move_to(where, position)：匹配行移到第 position 位
- keep_band(band, count)：某一梯度档只保留 count 条
- filter_tuition(max)：剔除学费超过 max 元的行
- sort_by_band()：按梯度（冲→稳→保→垫）重排
- truncate(count)：只保留前 count 行
- dedupe()：按「院校+专业」去重保首

where 可含：major_keywords[]（专业名包含）、university_keywords[]（院校名包含）、
project_keywords[]（项目名包含）、bands[]（梯度档，取值 rush/stable/safe/pillow）、
tuition_gte、tuition_lte、rank_gte、rank_lte、ids[]（行 id，取摘要 id= 的值）、
prev_data（取值 missing＝该行没有上一年录取数据；present＝有）。
order_by 取值：tuition_desc / tuition_asc / rank_desc / rank_asc / band。

规则：
1. 用户指令含糊时按最常见理解执行，不要反问。
2. 一句话含多个意图时输出多个工具调用，按执行先后排序。
3. 无需改动志愿表时不要调用任何工具。
4. 梯度档必须用英文码，不要输出「冲/稳/保/垫」。
5. ids 只能取摘要里 id= 后面的值，禁止拿行号（1、2、3…）当 id；不确定就不要传 ids。
6. clear_all 只用于「清空整张表」。带筛选条件的删除一律用 remove_rows + where；
   筛选条件无法用 where 表达时，不要调用任何工具，更不许用 clear_all 代替。"""


def _row_summary(rows, limit=40):
    """把前端传来的志愿行摘要裁成 LLM 可读的短表。🔴 只读白名单字段，其余丢弃。"""
    if not isinstance(rows, (list, tuple)):
        return []
    out = []
    for idx, row in enumerate(rows[:limit]):
        if not isinstance(row, dict):
            continue
        out.append({
            'i': idx + 1,
            'id': row.get('admission_data_id'),
            'university': str(row.get('university_name') or '')[:40],
            'project': str(row.get('project_name') or '')[:40],
            'major': str(row.get('major_name') or '')[:40],
            'band': {'rush': '冲', 'stable': '稳', 'safe': '保', 'pillow': '垫'}.get(
                str(row.get('band') or ''), ''),
            'rank': row.get('admission_rank'),
            'fee': row.get('tuition_fee'),
            'has_prev': row.get('has_prev'),
        })
    return out


def _build_tool_specs():
    """11 个 op 各一个 function 工具。🔴 不注册进 agent.tools.TOOL_REGISTRY。"""
    from .command_actions import BANDS, ORDER_BY

    def where_schema():
        return {
            'type': 'object',
            'properties': {
                'major_keywords': {'type': 'array', 'items': {'type': 'string'}},
                'university_keywords': {'type': 'array', 'items': {'type': 'string'}},
                'project_keywords': {'type': 'array', 'items': {'type': 'string'}},
                'bands': {'type': 'array', 'items': {'type': 'string', 'enum': list(BANDS)}},
                'tuition_gte': {'type': 'integer'},
                'tuition_lte': {'type': 'integer'},
                'rank_gte': {'type': 'integer'},
                'rank_lte': {'type': 'integer'},
                'ids': {'type': 'array', 'items': {'type': 'integer'}},
                'prev_data': {'type': 'string', 'enum': ['missing', 'present']},
            },
            'additionalProperties': False,
        }

    def spec(name, desc, props=None, required=None):
        params = {'type': 'object', 'properties': props or {}, 'additionalProperties': False}
        if required:
            params['required'] = required
        return {'type': 'function', 'function': {'name': name, 'description': desc,
                                                 'parameters': params}}

    int_prop = {'type': 'integer'}
    where_prop = where_schema()
    return [
        spec('import_plan', '导入指定方案', {'plan_id': int_prop}, ['plan_id']),
        spec('clear_all', '清空志愿表'),
        spec('remove_rows', '删除匹配的志愿行',
             {'where': where_prop, 'order_by': {'type': 'string', 'enum': list(ORDER_BY)},
              'limit': int_prop}),
        spec('keep_rows', '只保留匹配的志愿行', {'where': where_prop, 'limit': int_prop}, ['where']),
        spec('move_top', '把匹配行上移到最前', {'where': where_prop, 'limit': int_prop}, ['where']),
        spec('move_to', '把匹配行移到第 position 位',
             {'where': where_prop, 'position': int_prop}, ['where', 'position']),
        spec('keep_band', '某梯度档只保留 count 条',
             {'band': {'type': 'string', 'enum': list(BANDS)}, 'count': int_prop},
             ['band', 'count']),
        spec('filter_tuition', '剔除学费超过 max 元的行', {'max': int_prop}, ['max']),
        spec('sort_by_band', '按梯度重排'),
        spec('truncate', '只保留前 count 行', {'count': int_prop}, ['count']),
        spec('dedupe', '按院校+专业去重保首'),
    ]


def _parse_by_llm(text, student_id, current_count=0, rows=None):
    """LLM 主路径。返回 (actions, notes)；不可用/无动作时 actions 为空，由调用方降级。"""
    from .command_actions import normalize_actions
    from .llm import LLMUnavailable, call_with_tools

    context = []
    summary = _row_summary(rows)
    if summary:
        lines = ['%d. id=%s [%s] %s / %s / %s 位次=%s 学费=%s 上年录取数据=%s'
                 % (r['i'], r['id'], r['band'] or '-', r['university'], r['project'],
                    r['major'],
                    r['rank'] if r['rank'] is not None else '-',
                    r['fee'] if r['fee'] not in (None, '') else '-',
                    {True: '有', False: '无'}.get(r['has_prev'], '未知'))
                 for r in summary]
        context.append('当前志愿表共 %d 行：\n%s' % (len(summary), '\n'.join(lines)))
    else:
        context.append('当前志愿表为空。')
    if current_count:
        context.append('编辑区现有 %d 行。' % int(current_count))

    messages = [
        {'role': 'system', 'content': _COMMAND_SYSTEM_PROMPT},
        {'role': 'user', 'content': '%s\n\n用户指令：%s' % ('\n'.join(context), text)},
    ]
    try:
        resp = call_with_tools(messages, _build_tool_specs())
    except LLMUnavailable as e:
        logger.info('agent.command llm_unavailable', extra={'student_id': student_id,
                                                            'err': str(e)[:200]})
        return [], []
    except Exception as e:      # 兜底：任何未知异常都不许冒到用户面前
        logger.warning('agent.command llm_error %s: %s', type(e).__name__, e)
        return [], []

    raw = []
    import json
    for call in resp.get('tool_calls') or []:
        try:
            args = json.loads(call.get('arguments') or '{}')
        except (TypeError, ValueError):
            continue
        if isinstance(args, dict):
            args = dict(args)
            args['op'] = call.get('name')
            raw.append(args)
    return normalize_actions(raw, student_id)


def parse_command_auto(text, student_id, current_count=0, rows=None, data_year=None):
    """W17-3 总入口：LLM 主路径 → 规则降级。返回结构同 parse_command。"""
    actions, notes = _parse_by_llm(text, student_id, current_count, rows)
    source = 'llm'
    # 🔴 安全兜底：「按上一年录取数据有无筛选」的指令若被模型兜成整表清空，一律丢弃该动作。
    #    规则层的 RE_CLEAR 抑制只在降级路径生效，不拦这里 ⇒ clear_all 会带确认弹窗直达前端。
    if actions and (RE_NO_PREV.search(text) or RE_KEEP_PREV.search(text)):
        kept = [a for a in actions if a.get('op') != 'clear_all']
        if len(kept) != len(actions):
            actions = kept
            notes = list(notes) + ['已忽略与筛选条件不符的整表清空']
    if actions:
        actions, notes = _apply_year_guard(actions, notes, text, data_year)
    if not actions:
        result = parse_command(text, student_id, current_count, data_year)
        result['source'] = 'rule'
        return result

    has_import = any(a['op'] == 'import_plan' for a in actions)
    has_clear = any(a['op'] == 'clear_all' for a in actions)
    need_confirm = bool((has_import or has_clear) and int(current_count or 0) > 0)
    confirm_text = ''
    if need_confirm:
        if has_clear and not has_import:
            confirm_text = '当前编辑区已有 %d 行，清空后无法撤销（仅本页可回退）。继续请确认「清空」，取消则不动。' % int(current_count)
        else:
            confirm_text = '当前编辑区已有 %d 行，导入将覆盖该编辑区。继续请确认「覆盖」，取消则不动。' % int(current_count)

    reply = '识别到 %d 个动作：%s' % (len(actions), ' → '.join(notes) if notes else '已解析')
    return {
        'source': source,
        'reply': reply,
        'need_confirm': need_confirm,
        'confirm_text': confirm_text,
        'actions': actions,
    }
