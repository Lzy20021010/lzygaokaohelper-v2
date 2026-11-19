# -*- coding: utf-8 -*-
"""BE-W16-1：报考批次派生（方案 §4.6）。

规则（Lzy 11-11 14:42 口径）：
- GK 福建：`成绩 >= 当年本科批控制线 − 20` ⇒ 具本科批资格；否则仅专科批。
- VE（高职分类）：所有科类仅专科批（官方无一分一段表，不做分数判断）。
- 🔴 当前 `settings.BATCH_UG_ENABLED = False` ⇒ `allowed` 恒 ['ZK']；
  （`BATCH_UG_ENABLED` 为历史命名，语义是本科批 `BK` 的开关）
  `computed` 保留真实计算值，开关打开即可用（不是空壳）。
"""
from django.conf import settings

BATCH_BK = 'BK'
BATCH_ZK = 'ZK'
UG_GAP = 20            # 本科线下 20 分以内仍具本科批资格（历史命名，与批次码无关）


def _benke_line(student):
    """当年该科类本科批控制线（分）。查不到 ⇒ None（绝不就近取年、绝不猜）。"""
    from core_data.models import ScoreRankTable
    p = getattr(student, 'exam_province', None) or 'FJ'
    return (ScoreRankTable.objects
            .filter(province=p, exam_type='GK',
                    candidate_type=student.candidate_type,
                    admission_year=student.admission_year,
                    batch_line='BK')
            .values_list('score', flat=True).first())


def _score_value(student):
    try:
        return int(str(student.score).strip())
    except (TypeError, ValueError):
        return None


def resolve_allowed_batches(student):
    """返回 {allowed, computed, enabled_ug, benke_line, threshold, reason}"""
    line = _benke_line(student) if student.exam_type == 'GK' else None
    computed, reason = [BATCH_ZK], ''

    if student.exam_type == 'VE':
        reason = '高职分类考试统一专科批'
    elif line is None:
        reason = '本科线缺失，仅放行专科批'
    else:
        score = _score_value(student)
        if score is not None and score >= line - UG_GAP:
            computed = [BATCH_BK, BATCH_ZK]
            reason = '成绩在本科线−20 分以内，具备本科批资格'
        else:
            reason = '成绩低于本科线−20 分，仅专科批'

    enabled = bool(getattr(settings, 'BATCH_UG_ENABLED', False))
    allowed = computed if enabled else [BATCH_ZK]
    return {
        'allowed': allowed,
        'computed': computed,
        'enabled_ug': enabled,
        'benke_line': line,
        'threshold': (line - UG_GAP) if line is not None else None,
        'reason': reason if allowed == computed else (reason + '；本科批暂未开放'),
    }


def assert_batch_allowed(student, batch):
    """校验入参批次；不合法 ⇒ ValueError（视图转 400，禁静默降级）。"""
    info = resolve_allowed_batches(student)
    if batch not in info['allowed']:
        if batch == BATCH_BK:
            raise ValueError('本科批暂未开放，当前仅支持专科批')
        raise ValueError('批次 %r 不在允许范围 %r 内' % (batch, info['allowed']))
    return info
