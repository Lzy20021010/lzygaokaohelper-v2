"""检索文本里的确定性条件解析（T41）。

职责单一：从自由文本抠出**分数区间**，不猜、不编。
院校 / 专业 / 地域等条件仍由语义检索与前端 criteria 承担，本模块不参与。

两种基准（2026-11-14 裁定）：
  a 前一年实际录取分（默认）  -> lowest_score_min / lowest_score_max
  b 当年参考分（窄口径）      -> ref_score_min / ref_score_max
仅当文本出现 REF_HINTS 之一才启用 b，其余一律按 a。这是刻意收紧的窄口径：
a 是库内真实录取分，用户说「去年 573 分」语义本就正确；若误判成参考分，
两列实测中位差 16 分，会返回错误的学校。后续补充说法只需往 REF_HINTS 加词，结构不动。

只有裸分数（如「573 分」）不生成区间——不替用户猜上下浮动幅度，仅在结果里标注已识别到分数。

纯规则实现，不调用大模型：一次检索多一次模型调用既慢又不可解释，
且本链路既有约定是「检索过程不默认调模型」。
"""
import re

# b 基准的触发词（窄口径，勿随意扩张）
REF_HINTS = ('参考分', '参考分数', '参考数据')

SCORE_MAX = 750.0
_NUM = r'\d{2,3}(?:\.\d+)?'

# 顺序即优先级：先区间（更具体），再单边
_PATTERNS = (
    # 573分上下30分 / 573左右30分 / 573分前后30分
    ('around', re.compile(rf'({_NUM})\s*分?\s*(?:上下|左右|前后|正负)\s*({_NUM})\s*分?')),
    # 570-600分 / 570~600分 / 570到600分 / 570分至600分
    ('range', re.compile(rf'({_NUM})\s*分?\s*(?:-|~|—|－|到|至)\s*({_NUM})\s*分')),
    # 570分-600（末尾无「分」）
    ('range', re.compile(rf'({_NUM})\s*分\s*(?:-|~|—|－|到|至)\s*({_NUM})(?!\d)')),
    # 参考分数450到480：两侧都不带「分」（「分」属于前面的"分数"）——仅在全文出现过「分」时启用
    ('range_lax', re.compile(rf'({_NUM})\s*(?:-|~|—|－|到|至)\s*({_NUM})(?!\d)')),
    # 550分以上 / 550分及以上
    ('gte', re.compile(rf'({_NUM})\s*分\s*(?:及)?以上')),
    # 600分以下 / 600分及以下
    ('lte', re.compile(rf'({_NUM})\s*分\s*(?:及)?以下')),
)


def _num(v):
    """整数值落 int，避免 criteria 里出现 573.0 这类噪音。"""
    f = float(v)
    return int(f) if f == int(f) else round(f, 1)


def _valid(v):
    return v is not None and 0 < float(v) <= SCORE_MAX


def parse_query_criteria(text):
    """解析文本里的分数区间。

    返回 dict：
      criteria   : {} 或 {lowest_score_min/max} / {ref_score_min/max}（两组不同时出现）
      basis      : None | 'a' | 'b'
      pattern    : None | 'around' | 'range' | 'gte' | 'lte'
      score_seen : 文本里是否出现过「N 分」（用于区分「没提分数」与「提了但没区间」）
    """
    out = {'criteria': {}, 'basis': None, 'pattern': None, 'score_seen': False}
    if not isinstance(text, str):
        return out
    s = text.strip()
    if not s:
        return out
    out['score_seen'] = bool(re.search(rf'{_NUM}\s*分', s))

    lo = hi = None
    pattern = None
    for name, rx in _PATTERNS:
        m = rx.search(s)
        if not m:
            continue
        if name == 'range_lax':
            # 两侧都没「分」时极易把年份/位次区间误当分数，要求全文出现过「分」才认
            if '分' not in s:
                continue
            name = 'range'
        a = float(m.group(1))
        try:
            b = float(m.group(2))
        except IndexError:
            b = None
        if name == 'around':
            if b is None:
                continue
            lo, hi = a - b, a + b
        elif name == 'range':
            if b is None:
                continue
            lo, hi = (a, b) if a <= b else (b, a)
        elif name == 'gte':
            lo, hi = a, None
        else:
            lo, hi = None, a
        pattern = name
        break

    if pattern is None:
        return out
    # 边界合法性：越界即整条区间作废（不裁剪，避免把「900 分」悄悄改成 750 分）
    if lo is not None and not _valid(lo):
        return out
    if hi is not None and not _valid(hi):
        return out
    if lo is not None and hi is not None and lo > hi:
        lo, hi = hi, lo

    basis = 'b' if any(h in s for h in REF_HINTS) else 'a'
    key_lo, key_hi = (('ref_score_min', 'ref_score_max') if basis == 'b'
                      else ('lowest_score_min', 'lowest_score_max'))
    crit = {}
    if lo is not None:
        crit[key_lo] = _num(lo)
    if hi is not None:
        crit[key_hi] = _num(hi)
    out.update(criteria=crit, basis=basis, pattern=pattern, score_seen=True)
    return out
