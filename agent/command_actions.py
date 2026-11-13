# -*- coding: utf-8 -*-
"""W17-3 · 全局指令动作闭集 + 工具规格 + 归一化校验。

🔴 只读：本模块不写任何表，不做任何业务执行（执行在前端编辑区）。
🔴 不 import dashscope：LLM 调用一律走 agent.llm.call_with_tools（唯一出口）。
🔴 不注册进 agent.tools.TOOL_REGISTRY（M3-2 契约恰 7 条，不得污染）。
"""
import logging

from workflow.models import Plan

logger = logging.getLogger(__name__)

MAX_ACTIONS = 20          # 单条指令最多动作数（防 LLM 超长返回）
MAX_ROWS = 40             # 志愿表上限
MAX_KEYWORDS = 5          # 每个关键词列表最多 5 个
MAX_KEYWORD_LEN = 30      # 单个关键词最长 30 字
MAX_MONEY = 10 ** 6       # 学费上限钳制

# 动作闭集：新增动作必须同时改 FE-W17-3 的 AgentOp 并集，否则前端 default 分支静默丢弃
AGENT_OPS = (
    'import_plan', 'clear_all', 'remove_rows', 'keep_rows', 'move_top',
    'move_to', 'keep_band', 'filter_tuition', 'sort_by_band', 'truncate', 'dedupe',
)

NO_ARG_OPS = ('clear_all', 'sort_by_band', 'dedupe')

# 🔴 动作中文名：notes 会被 agent/command.py 拼进用户可见回复
#    （「识别到 N 个动作：…」），禁直接回英文 op 名。
OP_LABEL = {
    'import_plan': '导入方案',
    'clear_all': '清空志愿表',
    'remove_rows': '删除指定行',
    'keep_rows': '保留指定行',
    'move_top': '置顶',
    'move_to': '移动到指定位置',
    'keep_band': '按梯度保留',
    'filter_tuition': '按学费筛选',
    'sort_by_band': '按梯度档排序',
    'truncate': '只保留前若干行',
    'dedupe': '去除重复行',
}

WHERE_KEYS = (
    'major_keywords', 'university_keywords', 'project_keywords', 'bands',
    'tuition_gte', 'tuition_lte', 'rank_gte', 'rank_lte', 'ids', 'prev_data',
)

KEYWORD_WHERE = ('major_keywords', 'university_keywords', 'project_keywords')
MONEY_WHERE = ('tuition_gte', 'tuition_lte')
RANK_WHERE = ('rank_gte', 'rank_lte')

BANDS = ('rush', 'stable', 'safe', 'pillow')
PREV_DATA = ('missing', 'present')
# LLM 偶尔仍会吐中文档位：宽容转换一次，转换后仍不在 BANDS 才丢弃（不拒绝常见写法，也不放行乱写）
BAND_CN = {'冲': 'rush', '稳': 'stable', '保': 'safe', '保底': 'safe',
           '垫': 'pillow', '垫底': 'pillow'}
ORDER_BY = ('tuition_desc', 'tuition_asc', 'rank_desc', 'rank_asc', 'band')


def _as_band(value):
    """归一梯度档：英文码或中文档名均可；非法返回 None。"""
    text = str(value or '').strip()
    if text in BANDS:
        return text
    return BAND_CN.get(text)


def _as_int(value, lo, hi):
    """转 int 并钳制到 [lo, hi]；不可转返回 None。"""
    try:
        n = int(float(value))
    except (TypeError, ValueError):
        return None
    return max(lo, min(hi, n))


def _as_keywords(value):
    """归一关键词列表：去空、去超长、截前 MAX_KEYWORDS 个。"""
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    out = []
    for item in value:
        text = str(item or '').strip()
        if text and len(text) <= MAX_KEYWORD_LEN:
            out.append(text)
        if len(out) >= MAX_KEYWORDS:
            break
    return out


def normalize_where(raw):
    """归一 where；全空返回 {}（表示"不施加条件"，由调用方按语义决定是否合法）。"""
    if not isinstance(raw, dict):
        return {}
    where = {}
    for key in KEYWORD_WHERE:
        kws = _as_keywords(raw.get(key))
        if kws:
            where[key] = kws
    bands = [b for b in (_as_band(x) for x in (raw.get('bands') or [])) if b]
    if bands:
        where['bands'] = list(dict.fromkeys(bands))
    for key in MONEY_WHERE:
        n = _as_int(raw.get(key), 0, MAX_MONEY)
        if n is not None:
            where[key] = n
    for key in RANK_WHERE:
        n = _as_int(raw.get(key), 0, 10 ** 9)
        if n is not None:
            where[key] = n
    prev_data = str(raw.get('prev_data') or '').strip()
    if prev_data in PREV_DATA:
        where['prev_data'] = prev_data
    ids = []
    for item in (raw.get('ids') or []):
        n = _as_int(item, 1, 10 ** 12)
        if n is not None:
            ids.append(n)
    if ids:
        where['ids'] = ids[:MAX_ROWS]
    return where


def _resolve_plan_rows(plan_id, student_id):
    """🔴 安全边界：LLM 给的 plan 必须存在且属当前考生；rows 由库值覆盖，绝不用 LLM 返回的行。

    返回 (plan, rows)；任一不满足返回 (None, [])。
    """
    pid = _as_int(plan_id, 1, 10 ** 12)
    if pid is None:
        return None, []
    plan = Plan.objects.filter(pk=pid, student_id=student_id).first()
    if plan is None:
        return None, []
    rows = (plan.content or {}).get('optimal_plan') or []
    if not isinstance(rows, list):
        return None, []
    return plan, rows[:MAX_ROWS]


def normalize_actions(raw_actions, student_id):
    """闭集 + 参数校验 + 安全二次解析。返回 (actions, notes)。

    丢弃规则（逐条记 note，不抛错 —— LLM 幻觉不得打断整条指令）：
      · op 不在 AGENT_OPS
      · where 为空但仍必填（keep_rows / move_top / move_to）
      · import_plan 的 plan_id 不存在或越权
      · 数值参数无法转换
    上限：动作数 > MAX_ACTIONS 截断。
    """
    actions, notes = [], []
    if not isinstance(raw_actions, (list, tuple)):
        return actions, notes
    for raw in raw_actions:
        if len(actions) >= MAX_ACTIONS:
            notes.append('动作数超过 %d，已截断' % MAX_ACTIONS)
            break
        if not isinstance(raw, dict):
            continue
        op = str(raw.get('op') or '').strip()
        if op not in AGENT_OPS:
            notes.append('忽略未知动作「%s」' % (op or '空'))
            continue

        action = {'op': op}

        if op == 'import_plan':
            plan, rows = _resolve_plan_rows(raw.get('plan_id'), student_id)
            if plan is None:
                notes.append('导入动作的 plan_id 无效或不属当前考生，已忽略')
                continue
            if not rows:
                notes.append('方案「%s」无可导入的志愿行' % plan.name)
                continue
            action.update({'plan_id': plan.pk, 'plan_name': plan.name,
                           'row_count': len(rows), 'rows': rows})
            notes.append('导入方案「%s」(%d 行)' % (plan.name, len(rows)))

        elif op in ('remove_rows', 'keep_rows', 'move_top', 'move_to'):
            where = normalize_where(raw.get('where'))
            # 🔴 安全兜底：remove_rows 空条件 ≡ 全表删除（前端 matchWhere 无条件恒真），
            #    与 keep_rows 同桌必填，否则「条件表达不出来」会静默退化成清空。
            if op in ('remove_rows', 'keep_rows', 'move_top', 'move_to') and not where:
                notes.append('动作「%s」缺少筛选条件，已忽略' % OP_LABEL.get(op, op))
                continue
            action['where'] = where
            if op == 'move_to':
                pos = _as_int(raw.get('position'), 1, MAX_ROWS)
                if pos is None:
                    notes.append('移动到指定位置时缺少有效位置，已忽略')
                    continue
                action['position'] = pos
            else:
                limit = _as_int(raw.get('limit'), 0, MAX_ROWS)
                if limit:
                    action['limit'] = limit
                order = str(raw.get('order_by') or '').strip()
                if order in ORDER_BY:
                    action['order_by'] = order
            notes.append('%s（条件 %d 项）' % (OP_LABEL.get(op, op), len(where)))

        elif op == 'keep_band':
            band = _as_band(raw.get('band'))
            if band is None:
                notes.append('按梯度保留时档位非法，已忽略')
                continue
            count = _as_int(raw.get('count'), 0, MAX_ROWS)
            if count is None:
                notes.append('按梯度保留时缺少有效数量，已忽略')
                continue
            action.update({'band': band, 'count': count})
            notes.append('保留 %s 档 %d 条' % (band, count))

        elif op == 'filter_tuition':
            mx = _as_int(raw.get('max'), 0, MAX_MONEY)
            if mx is None:
                notes.append('按学费筛选时缺少有效上限，已忽略')
                continue
            action['max'] = mx
            notes.append('剔除学费超过 %d 的行' % mx)

        elif op == 'truncate':
            count = _as_int(raw.get('count'), 0, MAX_ROWS)
            if count is None:
                notes.append('只保留前若干行时缺少有效数量，已忽略')
                continue
            action['count'] = count
            notes.append('只保留前 %d 行' % count)

        elif op in NO_ARG_OPS:
            notes.append(OP_LABEL.get(op, op))

        actions.append(action)
    return actions, notes
