# -*- coding: utf-8 -*-
"""M4-3 方案采纳/修改率评测核心：考生构造 ＋ 生成（缓存打桩）＋ 匹配 ＋ 指标 ＋ 窗口上限。

红线（词 §五）：不写库；不 import dashscope/QwenAnalyzer；不改 PlanGenerator；
`unmatchable` 不进采纳率分母；null≠0。generator 可注入（词 §三），单测用 fake。

🔴 未保存哨兵 id（词 §4.1 的落地勘校，已在回执登记）：
`PlanGenerator._generate_result` 以 `int(student.id)` 落 `student_id`，真·未保存实例
`id=None` 会 TypeError 直接打断评测。评测侧对无 `existing_student_id` 的案例赋
**未落库哨兵 id**（EPHEMERAL_ID_BASE 起——现网 id 为个位数，9 开头 7 位永不碰撞）：
实例仍不 save、Student count 不变；`student.profile` 照常 DoesNotExist ⇒
`_get_student_preferences` 走 except 返回 {}——与词 §2.8「未保存实例拿不到偏好 ⇒
窗口＝全池前 500/200」的行为逐字一致，仅避开崩溃。`student_source` 仍报 `ephemeral`。
"""
import time
from unittest.mock import patch

from common.utils.CacheManager import CacheManager

from core_data.models import AdmissionData, AdmissionMajorCode
from workflow.models import Student

from .resolver import resolve_expected_hits

EPHEMERAL_ID_BASE = 900_000
LAST_CACHE_COUNTERS = {}   # M4-3-OC-2：最近一次 generate_for_case 的分族缓存计数（探针/报告取证用）
RISKS = ('aggressive', 'balanced', 'conservative')
MIN_ELAPSED_S = 0.1        # 词 §五 红线 3：耗时下限门（<0.1s＝串档/短路自供状）


class ShortCircuitSuspect(RuntimeError):
    """单例耗时低于下限——按红线 3「立即停手」语义抛错（CLI 记入 errors，其余例照跑）。"""


class EphemeralSeq:
    """哨兵 id 计数器（一次评测进程内不复用）。"""

    def __init__(self, start=EPHEMERAL_ID_BASE):
        self._n = start

    def next(self):
        self._n += 1
        return self._n


def build_student(case, seq):
    """词 §4.1：有 existing_student_id ⇒ 只读 get；否则未保存实例（不 save、不编姓名）。"""
    if case.existing_student_id:
        return Student.objects.get(pk=case.existing_student_id), 'db:%d' % case.existing_student_id
    student = Student(                      # 🔴 绝不 .save()
        id=seq.next(),                      # 见模块 docstring：仅内存实例的哨兵主键
        name='',                            # DATA-7 WONTFIX：空名一等公民
        gender=case.gender,
        exam_province=case.exam_province,
        admission_year=case.admission_year,
        exam_type=case.exam_type,
        candidate_type=case.candidate_type,
        optional_subjects=case.optional_subjects,
        score=str(case.score),              # 🔴 模型是 CharField（StudentModel.py:190/198）
        rank=str(case.rank) if case.rank else '',
        origin_area=case.origin_area,
    )
    assert student._state.adding, '未保存实例才允许进入评测（零写库红线自证）'
    return student, 'ephemeral'


def generate_for_case(generator, student, risk, min_elapsed=MIN_ELAPSED_S):
    """词 §4.2 缓存打桩：patch PlanGenerator.CacheManager，get→None、set→计数。

    打桩是为了**证明**没有命中（不是为了跑得快）：断言每例**方案键族** `get` 恰 1 次、命中 0；
    耗时 < min_elapsed ⇒ ShortCircuitSuspect。返回 (result, elapsed, get_calls, set_calls, hits)。

    🔴 M4-3-OC-2 配套修订（原语不改，只修误计数）：本笔新增「档位锚点池」缓存族
    （`cache:ai_analysis:tier_anchor:*`，每例最多 4 次读），旧实现用 `cm.get.call_count`
    不分成因 ⇒ 会把合法的新键族读算进红线，报「get 调用数=5（打桩失效？）」而全线误红。
    现按**键前缀分族计数**：红线仍只看方案键族（恰 1 次 get、0 命中，与 M4-3 原意逐字等价），
    `cache` 汇总口径保持「方案键族 5/0/5」⇒ 与 OC-3 验收数字继续可比；
    锚点池的读/未命中数另存 ancillary_* 供 OC-2 判据（§11.2 假绿陷阱一）取证。
    """
    # 🔴 分族只按「新键族」挖出去：tier_anchor 前缀者算 ancillary，其余（含单测 fake 传的任意键）
    #    一律算方案键族 ⇒ 旧口径逐字不变、不会把原红线放宽成 0 次。
    anc_prefix = CacheManager.get_key('ai_analysis', 'tier_anchor')
    counters = {'plan_get': 0, 'plan_set': 0, 'ancillary_get': 0, 'ancillary_set': 0}

    def _is_ancillary(key):
        return str(key).startswith(anc_prefix)

    def _get(key, *args, **kwargs):
        counters['ancillary_get' if _is_ancillary(key) else 'plan_get'] += 1
        return None

    def _set(key, value, timeout=None):
        counters['ancillary_set' if _is_ancillary(key) else 'plan_set'] += 1

    with patch('ai_analysis.services.PlanGenerator.CacheManager') as cm:
        cm.get.side_effect = _get
        cm.set.side_effect = _set
        t0 = time.perf_counter()
        result = generator.generate_optimal_plan(student, risk_preference=risk)
        elapsed = time.perf_counter() - t0
        get_calls, set_calls = counters['plan_get'], counters['plan_set']
    if get_calls != 1:
        raise AssertionError('方案键族 cache.get 调用数=%d（每例必须恰 1 次，打桩失效？）' % get_calls)
    if elapsed < min_elapsed:
        raise ShortCircuitSuspect('elapsed=%.4fs < %.1fs——疑似串档/缓存短路（VERIFY-38）'
                                  % (elapsed, min_elapsed))
    LAST_CACHE_COUNTERS.clear()
    LAST_CACHE_COUNTERS.update(counters)   # 供探针/报告取证，不塞进业务返回体
    return result, elapsed, get_calls, set_calls, 0


def gradient_dist_of(result):
    """rush/stable/safe ＋ ungraded（M3-8：VE 不定档 ⇒ 全落 ungraded，设计如此）。"""
    dist = {k: (result.get('gradient_distribution') or {}).get(k, {}).get('count', 0)
            for k in ('rush', 'stable', 'safe')}
    dist['ungraded'] = int(result.get('ungraded_count') or 0)
    return dist


def compute_plan_metrics(case, plan_items, resolve_fn=resolve_expected_hits):
    """词 §4.4 指标 ＋ §4.3 匹配（唯一反查方式：四元组精确，🔴 禁 icontains）。

    返回 (metrics, detail)：detail=unmatchable 明细（major_name 空 / 库内查无 ⇒ 不进分母）。
    E 空 ⇒ 比率类 null；|M|=0 ⇒ adoption null（不把「字段缺失」算成「推荐错了」）。
    """
    E = set(case.expected_admission_data_ids)
    G = list(plan_items or [])
    n_match = adopted = union_hits = 0
    union = set()
    detail = []
    for g in G:
        u, m = g.get('university_name'), g.get('major_name')
        if not u or not m:
            detail.append({'case_id': case.case_id, 'university_name': u, 'major_name': m,
                           'reason': 'major_name 为空' if not m else 'university_name 为空'})
            continue
        ids = set(resolve_fn(u, m, case.admission_year, case.candidate_type))
        if not ids:
            detail.append({'case_id': case.case_id, 'university_name': u, 'major_name': m,
                           'reason': '库内无此「院校＋专业」（反查候选集为空）'})
            continue
        n_match += 1
        if ids & E:
            adopted += 1
            union_hits += len(ids & E)
        union |= ids
    # E 空 ⇒ 该例不可评（S5 判据口径）：adoption/modify/coverage 全 null，n_scored 减 1；
    # 🟡 词 §4.4 公式仅规定 |M|=0⇒null，S5 又要求「E 置空 ⇒ adoption/coverage null」——
    #    取判据侧为准，已在回执登记请 PM 复核。
    adoption = (adopted / n_match) if (n_match and E) else None
    return {
        'total_slots': len(G),
        'expected_ids': len(E),
        'matchable': n_match,
        'adopted': adopted,
        'adoption': adoption,
        'modify': (1 - adoption) if adoption is not None else None,
        'unmatchable_rate': ((len(G) - n_match) / len(G)) if G else None,
        'coverage': (len(E & union) / len(E)) if E else None,
    }, detail


def ceiling_of(expected_ids, window_ids):
    """词 §4.5：ceiling = |E ∩ Window| / |E|（E 空 ⇒ null）。纯函数便于单测。"""
    E, W = set(expected_ids), set(window_ids)
    return (len(E & W) / len(E)) if E else None


def get_window_and_pool(generator, student):
    """CLI 专用（触库，只读）：调用生成时的**同一**私有窗口逻辑（词 §4.5 刻意为之）。

    返回 (window_size, pool_size, Window_c ids set, prefs)。pool_size＝镜像过滤链的
    未截断 count()（exam/year/ct ＋ 可选 region__in，与 _get_candidate_majors 一致）。
    """
    prefs = generator._get_student_preferences(student)
    window = generator._get_candidate_majors(student, prefs)
    ids = [m.id for m in window]
    Window_c = set(AdmissionData.objects.filter(
        admission_major_id__in=ids).values_list('id', flat=True))
    qs = AdmissionMajorCode.objects.filter(
        admission_code__exam_type=student.exam_type,
        admission_code__admission_year=student.admission_year,
        candidate_type=student.candidate_type)
    if prefs.get('preferred_regions'):
        provinces = prefs['preferred_regions'].get('provinces', [])
        if provinces:
            qs = qs.filter(admission_code__university__region__in=provinces)
    return len(window), qs.count(), Window_c, prefs


def macro(values):
    vals = [v for v in values if v is not None]
    return ((sum(vals) / len(vals) if vals else None), len(vals))


def macro_block(rows):
    """rows=[per-case 指标行]；null 不入平均，每键并报 n_scored（🔴 防把 null 当 0）。"""
    blk = {}
    for key in ('adoption', 'modify', 'coverage', 'coverage_norm', 'ceiling',
                'unmatchable_rate'):
        mean, n = macro([r.get(key) for r in rows])
        blk[key] = mean
        blk['n_scored_' + key] = n
    blk['n_scored'] = blk['n_scored_adoption']
    return blk
