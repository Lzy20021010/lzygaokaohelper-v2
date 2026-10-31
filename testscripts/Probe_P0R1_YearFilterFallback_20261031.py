"""P0-R1 验收探针 · 2026 届考生检索恒空修复
跑法（后端仓根）：
    /d/ProgramData/anaconda3/envs/gaokao_v2_env/python.exe manage.py shell -c "$(cat <本文件绝对路径>)"

判据设计原则：修复「年份无数据则剔除该键」必须同时满足两条相反方向
  - 不失效：库内不存在的年份（2026/1900）不得把结果清零
  - 不过度放开：业务筛选条件（科类/考试类型）无匹配时必须如实返回 0 条
两条互为反例，任一条单独通过都不足以证明修法正确。
"""
import time

from rag.retrieval import HybridRetriever

CASES = [
    # (编号, 说明, criteria, 期望类型)
    ('P1', '2026 单条件（库内无此年，剔键后无剩余条件）', {'admission_year': 2026}, 'gt0'),
    ('P2', '2025 单条件（库内有，行为不得变）', {'admission_year': 2025}, 'gt0'),
    ('P3', 'GK + ZZ（业务条件无匹配，必须如实 0 条）', {'exam_type': 'GK', 'candidate_type': 'ZZ'}, 'eq0'),
    ('P4', '2026 + GK + ZZ（剔年份后仍无匹配，必须 0 条）',
     {'admission_year': 2026, 'exam_type': 'GK', 'candidate_type': 'ZZ'}, 'eq0'),
    ('P5', '2026 + WL（剔年份后剩 WL，应有结果）', {'admission_year': 2026, 'candidate_type': 'WL'}, 'gt0'),
    ('P6', '1900（任意不存在年份同样剔除，禁特判 2026）', {'admission_year': 1900}, 'gt0'),
    ('P7', '空条件（不得回归）', None, 'gt0'),
]

h = HybridRetriever()
ok = fail = 0
try:
    for cid, desc, crit, expect in CASES:
        t0 = time.time()
        try:
            rows = h.search('计算机', criteria=crit, top_k=10)
            n = len(rows)
            err = None
        except Exception as e:                       # noqa: BLE001
            n = -1
            err = f'{type(e).__name__}: {e}'
        cost = time.time() - t0
        passed = (n > 0) if expect == 'gt0' else (n == 0)
        if err:
            passed = False
        ok, fail = (ok + 1, fail) if passed else (ok, fail + 1)
        mark = 'PASS' if passed else 'FAIL'
        print(f'[{mark}] {cid} {desc} -> n={n} expect={expect} {cost:.2f}s'
              + (f' ERROR={err}' if err else ''))
finally:
    h.close()

print(f'\nSUMMARY  {ok} passed / {fail} failed / {len(CASES)} total')
print('RESULT', 'ALL PASS' if fail == 0 else f'{fail} FAILED')
