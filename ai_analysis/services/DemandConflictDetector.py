"""需求语义矛盾检测（Q-12）。

🔴 设计约束（Lzy 2026-11-13 裁定）：
  1. **只提示不阻断** —— 只返回提示列表，绝不 raise、绝不改 status、绝不阻断分析结果
  2. 覆盖所有**可判定**的同类矛盾（M2/M3/M4/M7/M10），不可判定的（M1）给 info，禁静默
  3. 明确**不报警**的类型（M9 多值并存）必须保留说明，防误报
"""
import logging
import re

logger = logging.getLogger(__name__)

LEVEL_WARN = 'warn'
LEVEL_INFO = 'info'

# M1：无院校标记数据（Lzy 11:50 已确认「985/211 是参考项」）⇒ 只说事实，不做判定
_MSG_M1 = '院校类别偏好（985／211／双一流）当前无院校标记数据，无法据此筛选或校验，仅作参考记录'
_MSG_M3 = '高职分类考试统一按专科批报考，本科类需求无法满足'
# 🔴 BE-W20-6（Lzy 17:0x）：只认「本科批／本科层次教育」的明确意图，
#    不认「本科院校／本科层次的学校」等院校属性表述。
# 🔴 BE-W20-7（Lzy 19:5x）：白名单改为正则＋负向断言 —— 裸「本科」（「只要本科」
#    「本科就行」「非本科不上」）属就读层次意图，必须命中；「本科院校／本科学校／
#    本科线／本科批次线／录取线／本科层次的学校」属院校属性或分数线概念，排除。
_BATCH_UG_RE = re.compile(
    r'学士|本科(?!院校|学校|线|批次线|录取线|层次(?:的)?(?:院校|学校))'
)


def _wants_benke_batch(original_text=''):
    """需求是否明确要求本科批／本科层次教育（只读原文）。

    🔴 school_level 是**院校属性**（院校本身是本科还是专科），不是招生批次；
       本科院校普遍开设专科专业、同样在专科批投放计划（Lzy 11-11 裁定、
       demand_analysis.user.txt L42）。⇒ 绝不用 dim_pref.school_level 判批次意图。
    🔴 original_text 由调用方传入（_validate_and_enhance_data 的原文），禁依赖
       _raw_text_hint —— 该键全仓无人写入，曾导致 M3 恒不触发。
    ⚠️ 已知局限：「不想读本科」这类否定句仍会命中（与规则引擎同类局限），
       本笔不做否定语义识别。
    """
    return bool(_BATCH_UG_RE.search(str(original_text or '')))


def detect(student, preferences, original_text=''):
    """返回 [{'code':.., 'level':.., 'message':..}]；无矛盾返回 [].

    🔴 任何异常都被吞掉并返回 []（提示是旁路，绝不能连累主链路）。
    """
    try:
        return _detect(student, preferences, original_text)
    except Exception:            # noqa: BLE001 — 旁路失败即静默降级
        logger.exception('矛盾检测失败（已降级为无提示，不影响分析结果）')
        return []


def _detect(student, preferences, original_text=''):
    from .BatchResolver import resolve_allowed_batches

    out = []
    dim = preferences.get('dim_pref') or {}
    br = resolve_allowed_batches(student) if student is not None else None

    # —— M2 分数 vs 报考批次（GK 且低于本科线−20，且需求明确要求本科批）——
    if br and getattr(student, 'exam_type', None) == 'GK' \
            and br.get('benke_line') is not None and 'UG' not in br.get('computed', []) \
            and _wants_benke_batch(original_text):
        out.append({
            'code': 'M2', 'level': LEVEL_WARN,
            'message': '考生分数 %s 低于本科线 %s（减 20 分后仍不够），不具备本科批资格；'
                       '若需求中含「本科」，建议改为专科批目标'
                       % (getattr(student, 'score', None), br.get('benke_line')),
        })

    # —— M3 考试类型 vs 批次 ——
    if getattr(student, 'exam_type', None) == 'VE' and _wants_benke_batch(original_text):
        out.append({'code': 'M3', 'level': LEVEL_WARN, 'message': _MSG_M3})

    # —— M1 院校类别：无数据 ⇒ info（不判定）——
    if dim.get('school_category'):
        out.append({'code': 'M1', 'level': LEVEL_INFO, 'message': _MSG_M1})

    # —— M4 本科批意图 vs 批次资格（school_level 是院校属性，不作判据）——
    if br and _wants_benke_batch(original_text) \
            and br.get('benke_line') is not None and 'UG' not in br.get('computed', []):
        out.append({
            'code': 'M4', 'level': LEVEL_WARN,
            'message': '需求要求本科批，但考生分数不具备本科批资格（本科线 %s）'
                       % br.get('benke_line'),
        })

    # —— M7 地域互斥（依赖 Q-11 写入的 scope）——
    scopes = {r.get('scope') for r in (preferences.get('region_preference') or [])
              if isinstance(r, dict) and r.get('scope')}
    if 'IN' in scopes and 'OUT' in scopes:
        out.append({'code': 'M7', 'level': LEVEL_WARN,
                    'message': '需求同时要求「省内」与「省外」，二者互斥，请确认是否两者都要'})

    # —— M10 办学性质互斥 ——
    nat = set(dim.get('school_nature') or [])
    if 'PU' in nat and 'PR' in nat:
        out.append({'code': 'M10', 'level': LEVEL_WARN,
                    'message': '需求同时包含「公办」与「民办」，二者互斥，请确认'})

    # 🔴 M9 防误报：career_goal 多值（EM＋PG 等）**不是矛盾**，此处刻意不做任何判断
    # 🔴 M6 学费：tuition_fee 是字符串且含「待定」，数据不可靠，刻意不做
    # 🔴 M8 省份无院校：实测 31 省全有院校（西藏 7 所），恒不命中，刻意不做
    return out
