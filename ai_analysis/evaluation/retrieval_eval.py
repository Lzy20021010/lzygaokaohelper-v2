# -*- coding: utf-8 -*-
"""M4-2 检索命中率评测核心：指标纯函数 + 评测主循环。

红线（词 §五）：searcher 由外部注入（§4.2），本模块🔴 不在顶层实例化任何服务/连接、
不 import dashscope/QwenAnalyzer/DemandAnalysisDispatcher；不写库；不做 LLM 需求解析
（口径 §2.6：LLM 非确定 ⇒ 基线不可复现；混入解析则命中率低无法归因；全链路属 M4-7）。

指标逐字按词 §4.1，禁止改名/增删。聚合防假绿：macro 只对非 null 取平均，
每段并报 n_scored；🔴 null≠0（C10 返回 0 条是真 0；precision 分母 0 是 null）。
"""
import time

CONFIGS = {
    'P1': {'candidate_k': 50,  'top_k': 100, 'structured_mode': 'filter'},  # 现网默认
    'P2': {'candidate_k': 200, 'top_k': 100, 'structured_mode': 'filter'},  # 上限（MAX_CANDIDATE_K）
}
TOP_KS = (10, 20, 50, 100)


def compute_metrics(expected_ids, returned_ids, top_ks=TOP_KS):
    """单例全指标（词 §4.1 逐字）。expected 为空集 ⇒ 比率类一律 null（None），不得当 0。"""
    E = set(expected_ids)
    R = list(returned_ids)[:100]
    m = {'n_returned': len(R)}
    inter_k = {}
    for k in top_ks:
        head = R[:k]
        inter = len(set(head) & E)
        inter_k[k] = inter
        m['hit@%d' % k] = 1 if inter else 0            # 二进制（词公式如此，E 空亦 0）
        m['recall@%d' % k] = (inter / len(E)) if E else None
        # E 空 ⇒ 全案不可评：precision 虽分母非 0（返回了条目）但交集恒 0 属空谈，
        # 按 null 处理（词 §4.1 聚合红线「禁止把 null 当 0」+ S4 的 n_scored 减 1 语义）。
        m['precision@%d' % k] = (inter / len(head)) if (E and head) else None
    first_rank = None
    if E:
        for i, rid in enumerate(R):
            if rid in E:
                first_rank = i + 1
                break
    m['first_rank'] = first_rank
    m['mrr'] = (1.0 / first_rank) if first_rank else (0.0 if E else None)
    denom100 = inter_k.get(100, len(set(R) & E))
    m['reach'] = m['recall@100'] if E else None           # 可达率别名 = recall_c(100)
    for k in top_ks:
        if k < 100:
            m['norm_recall@%d' % k] = (inter_k[k] / denom100) if denom100 else None
    m['size_ratio'] = (len(R) / len(E)) if E else None    # 返回规模/答案规模
    m['zero_result'] = (len(R) == 0)
    return m


def macro(values):
    """非 null 均值。返回 (mean|None, n_scored)。🔴 禁止把 None 当 0。"""
    vals = [v for v in values if v is not None]
    return ((sum(vals) / len(vals) if vals else None), len(vals))


def _agg_block(metric_rows):
    """对一组指标行算 macro 汇总段。metric_rows=[metrics dict]。"""
    block = {'n_cases': len(metric_rows)}
    for key in ('recall@10', 'recall@20', 'recall@50', 'recall@100',
                'precision@10', 'precision@20', 'precision@50', 'precision@100',
                'mrr', 'reach', 'norm_recall@10', 'norm_recall@50', 'size_ratio'):
        mean, n = macro([r.get(key) for r in metric_rows])
        block[key] = mean
        block['n_scored_' + key] = n
    block['n_scored'] = block['n_scored_recall@100']
    block['zero_result_cases'] = sum(1 for r in metric_rows if r.get('zero_result'))
    return block


def _ranked_ids(resp):
    out = []
    for item in (resp.get('results') or []):
        aid = item.get('admission_data_id')
        if aid is not None:
            out.append(int(aid))
    return out


def _search_once(searcher, case, cfg):
    """criteria 恒定三键（🔴 不加 region：那是院校所在省，会错杀省外志愿，词 §2.7③）；
    query 恒定 raw_demand 原样（不截断/不清洗/不加关键词，§4.3）。"""
    t0 = time.perf_counter()
    resp = searcher.search(
        query=case.raw_demand,
        criteria={'admission_year': case.admission_year,
                  'exam_type': case.exam_type,
                  'candidate_type': case.candidate_type},
        top_k=cfg['top_k'],
        structured_mode=cfg['structured_mode'],
        candidate_k=cfg['candidate_k'],
    )
    return _ranked_ids(resp), time.perf_counter() - t0


def run_eval(cases, searcher, *, configs=('P1', 'P2'), top_ks=TOP_KS,
             with_known_item=False, determinism=True):
    """评测主循环（searcher 注入；返回值不依赖任何全局单例）。

    determinism：词 §4.6——同一 searcher 实例把最后一个配置再跑一遍，逐例比
    (recall@100, n_returned)；🔴 禁止为对齐而清缓存/重建连接。
    已知项回归（§2.5）默认关：查询串自带答案标识，属自我实现，只能作功能回归
    （hit@1/MRR），不得当质量分。开启时对每例前 2 个 expected_hits 分项以
    「院校名 专业名」查询（需 resolver 反查该分项 id ⇒ 触库，只在 CLI 真实评测时用）。
    """
    config_ids = list(configs)
    latencies = []
    errors = []
    per_cfg_R = {}     # {cfg_id: {case_id: R}}
    per_cfg_m = {}     # {cfg_id: {case_id: metrics}}
    for cfg_id in config_ids:
        cfg = CONFIGS[cfg_id]
        Rs, Ms = {}, {}
        for case in cases:
            try:
                R, dt = _search_once(searcher, case, cfg)
            except Exception as e:
                errors.append({'case_id': case.case_id, 'error': type(e).__name__,
                               'stage': 'search:%s' % cfg_id})
                continue
            latencies.append(dt)
            Rs[case.case_id] = R
            Ms[case.case_id] = compute_metrics(case.expected_admission_data_ids, R, top_ks)
        per_cfg_R[cfg_id] = Rs
        per_cfg_m[cfg_id] = Ms

    det = {'two_runs_identical': None, 'diff_cases': [], 'ran': False}
    if determinism and config_ids and not any(e['stage'].endswith(config_ids[-1]) for e in errors):
        cfg = CONFIGS[config_ids[-1]]
        second = {}
        for case in cases:
            if case.case_id not in per_cfg_R[config_ids[-1]]:
                continue
            try:
                R, dt = _search_once(searcher, case, cfg)
            except Exception as e:
                errors.append({'case_id': case.case_id, 'error': type(e).__name__,
                               'stage': 'search:%s#2' % config_ids[-1]})
                continue
            latencies.append(dt)
            second[case.case_id] = R
        m2 = {cid: compute_metrics(c.expected_admission_data_ids, second[cid], top_ks)
              for c in cases if (cid := c.case_id) in second}
        first_cfg = config_ids[-1]
        diffs = []
        for cid, R2 in second.items():
            a, b = per_cfg_m[first_cfg].get(cid), m2.get(cid)
            if a is None or b is None:
                continue
            if (a['recall@100'], a['n_returned']) != (b['recall@100'], b['n_returned']):
                diffs.append(cid)
        det.update({'two_runs_identical': (not diffs), 'diff_cases': diffs,
                    'ran': True, 'config': first_cfg})

    per_case = []
    for case in cases:
        row = {'case_id': case.case_id, 'year': case.admission_year,
               'exam_type': case.exam_type, 'candidate_type': case.candidate_type,
               'task_type': case.task_type,
               'n_expected': len(case.expected_admission_data_ids)}
        for cfg_id in config_ids:
            row[cfg_id] = per_cfg_m[cfg_id].get(case.case_id, {'error': True})
        base = config_ids[-1] if config_ids else None
        bm = row.get(base, {}) if base else {}
        row['reach'] = bm.get('reach')
        row['size_ratio'] = bm.get('size_ratio')
        row['zero_result'] = bm.get('zero_result')
        per_case.append(row)

    configs_out = []
    for cfg_id in config_ids:
        cfg = CONFIGS[cfg_id]
        ms = list(per_cfg_m[cfg_id].values())
        macro_blk = _agg_block(ms)
        sum_hit = sum(1 for r in ms if r.get('hit@100'))
        sum_expected = sum(len(c.expected_admission_data_ids) for c in cases
                           if c.case_id in per_cfg_m[cfg_id])
        sum_reach_hits = 0
        for c in cases:
            m = per_cfg_m[cfg_id].get(c.case_id)
            if m is not None and m.get('recall@100') is not None:
                sum_reach_hits += round(m['recall@100'] * len(c.expected_admission_data_ids))
        configs_out.append({
            'id': cfg_id, 'candidate_k': cfg['candidate_k'], 'top_k': cfg['top_k'],
            'structured_mode': cfg['structured_mode'], 'macro': macro_blk,
            'structure_limit': {'sum_hit_at_max': sum_hit,
                                'sum_expected': sum_expected,
                                'ratio': (sum_reach_hits / sum_expected) if sum_expected else None},
        })

    breakdown = {'by_exam_type': {}, 'by_year': {}, 'by_size': {}, 'by_task_type': {}}
    key_of = {'by_exam_type': lambda c: c.exam_type,
              'by_year': lambda c: str(c.admission_year),
              'by_size': lambda c: 'large' if len(c.expected_admission_data_ids) >= 50 else 'small',
              'by_task_type': lambda c: c.task_type}
    for dim, fn in key_of.items():
        for cfg_id in config_ids:
            groups = {}
            for c in cases:
                m = per_cfg_m[cfg_id].get(c.case_id)
                if m is None:
                    continue
                groups.setdefault(fn(c), []).append(m)
            for val, ms in groups.items():
                blk = breakdown[dim].setdefault(val, {})
                blk[cfg_id] = _agg_block(ms)

    known = {'enabled': bool(with_known_item), 'hit@1': None, 'mrr': None, 'n': 0,
             'caveat': '查询串含答案标识，属功能回归，不作质量分'}
    if with_known_item:
        from .resolver import resolve_expected_hits   # 延迟导入：仅已知项回归需要反查
        cfg = CONFIGS[config_ids[-1]]
        hits, mrrs = [], []
        for case in cases:
            parts = [p.strip() for p in (case.expected_hits or '').split(';') if p.strip()][:2]
            for p in parts:
                segs = p.split('|')
                if len(segs) != 3:
                    continue
                u, mname = segs[0].strip(), segs[1].strip()
                ids = set(resolve_expected_hits(u, mname, case.admission_year, case.candidate_type))
                if not ids:
                    continue
                try:
                    R, dt = _search_once_text(searcher, u + ' ' + mname, case, cfg)
                except Exception as e:
                    errors.append({'case_id': case.case_id, 'error': type(e).__name__,
                                   'stage': 'known_item'})
                    continue
                latencies.append(dt)
                rk = next((i + 1 for i, rid in enumerate(R) if rid in ids), None)
                hits.append(1 if (R and R[0] in ids) else 0)
                mrrs.append(1.0 / rk if rk else 0.0)
                known['n'] += 1
        if known['n']:
            known['hit@1'] = sum(hits) / len(hits)
            known['mrr'] = sum(mrrs) / len(mrrs)

    timing = {'cold_first_case_s': round(latencies[0], 2) if latencies else None,
              'warm_mean_s': round(sum(latencies[1:]) / len(latencies[1:]), 2) if len(latencies) > 1 else None,
              'total_s': None}
    return {'configs_out': configs_out, 'per_case': per_case, 'breakdown': breakdown,
            'known_item': known, 'timing': timing, 'determinism': det,
            'errors': errors, 'latencies': latencies}


def _search_once_text(searcher, query_text, case, cfg):
    """已知项回归专用：query 换成「院校名 专业名」，criteria 与主评测同构。"""
    t0 = time.perf_counter()
    resp = searcher.search(
        query=query_text,
        criteria={'admission_year': case.admission_year,
                  'exam_type': case.exam_type,
                  'candidate_type': case.candidate_type},
        top_k=cfg['top_k'], structured_mode=cfg['structured_mode'],
        candidate_k=cfg['candidate_k'])
    return _ranked_ids(resp), time.perf_counter() - t0
