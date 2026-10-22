# -*- coding: utf-8 -*-
"""M4-1a 评测集 schema（素材卡 v2.2 十七列的代码化）＋ 只读加载器。

🔴 schema 由素材卡定稿，加载器只服从、不发明（词 §一）：不得增删列、不得改列名。
🔴 本模块全程只读：不建 Student、不写任何表、不 import 任何 LLM/dashscope 相关模块（词 §五 红线 1/2）。

口径备注（词 §4.2 V20）：admission_year 与 existing_student_id 的年份口径**不强制一致**
（现网 5 例全在 2025），不要据此报错——代码里对应地**没有** V20 检查项，属刻意留白。
"""
import csv
import re
from dataclasses import dataclass, field

from workflow.models import Student

from .resolver import resolve_expected_hits, valid_candidate_types

# 17 列：列名与顺序 = 模板/素材卡定稿（V1 精确匹配，不做模糊容错——列名错就报错）。
COLUMNS = [
    'case_id', 'task_type', 'exam_province', 'admission_year', 'exam_type',
    'candidate_type', 'optional_subjects', 'gender', 'score', 'rank',
    'origin_area', 'raw_demand', 'expect_type', 'expected_hits',
    'plan_expect', 'notes', 'existing_student_id',
]

ALLOWED_TASK_TYPES = {'retrieval', 'plan', 'both'}
ALLOWED_YEARS = {2023, 2024, 2025}
ALLOWED_EXAM_TYPES = {'GK', 'VE'}
ALLOWED_GENDERS = {'M', 'F'}
ALLOWED_EXPECT_TYPES = {'hit', 'no_hit', 'free'}
OPTIONAL_SUBJECTS_RE = re.compile(r'^[A-Z]{2}(,[A-Z]{2})*$')


class EvalFileError(Exception):
    """文件不存在 / 编码错 / CSV 无法解析 ⇒ CLI 退出码 3。"""


@dataclass(frozen=True)
class EvalCase:
    """一行一例。字段与 CSV 17 列一一对应（词 §4.1）；数值列已转 int。"""
    case_id: str
    task_type: str            # retrieval | plan | both
    exam_province: str        # 本期恒 '福建'
    admission_year: int       # 2023 | 2024 | 2025
    exam_type: str            # GK | VE
    candidate_type: str       # WL/LS（GK）；GS 或细分码（VE）——合法集查库（§4.3）
    optional_subjects: str    # '' 或 'BI,PO'（VE 必须为空）
    gender: str               # M | F
    score: int
    rank: 'int | None'
    origin_area: str
    raw_demand: str
    expect_type: str          # hit | no_hit | free
    expected_hits: str        # 原始串保留，报错时可定位
    plan_expect: str
    notes: str
    existing_student_id: 'int | None'
    # ↓ 加载后由 resolver 填充，不来自 CSV。语义（M4-2）：检索结果 id ∈ 候选集 ⇒ 命中。
    expected_admission_data_ids: 'tuple[int, ...]' = ()


@dataclass
class LoadResult:
    """load_cases() 的聚合输出。schema_errors / unverifiable 的条目结构 = 词 §4.5 报告字段。"""
    file: str
    total: int = 0
    schema_errors: list = field(default_factory=list)
    unverifiable: list = field(default_factory=list)
    cases: list = field(default_factory=list)        # 通过 schema 的行（已填候选集）
    rows: list = field(default_factory=list)         # 原始行（含错误行）：coverage 只统计不判卷
    strict: bool = False


def _s(row, col):
    return (row.get(col) or '').strip()


def read_csv_rows(path: str):
    """读 UTF-8 带 BOM 模板（utf-8-sig；否则首列名带 \\ufeff，词 §2.4）。"""
    try:
        with open(path, encoding='utf-8-sig', newline='') as f:
            reader = csv.DictReader(f)
            header = list(reader.fieldnames or [])
            rows = list(reader)
    except FileNotFoundError:
        raise EvalFileError('文件不存在：%s' % path)
    except UnicodeDecodeError as e:
        raise EvalFileError('编码错（模板应为 UTF-8 带 BOM）：%s' % e)
    except csv.Error as e:
        raise EvalFileError('CSV 无法解析：%s' % e)
    return header, rows


def validate_cases(header, rows):
    """逐行结构校验 V1–V19（词 §4.2 全量实现）。

    返回 (schema_errors, row_unverifiable, built_cases_rows)：
    - V1（表头）失败即短路——列错位时逐行值不可信；
    - V7 依赖查库：该年×该类型合法集为空 ⇒ 不报错、判该行 unverifiable（§4.3）；
    - 有任一错误的行不进入构造（避免带病数据流入 M4-2）；
    - V20 刻意不检查（见模块 docstring）。
    """
    errors, row_unverifiable, ok_rows = [], [], []

    # ---- V1：表头精确匹配（多余/缺失/序错都报）----
    if header != COLUMNS:
        missing = [c for c in COLUMNS if c not in header]
        extra = [c for c in header if c not in COLUMNS]
        detail = '表头与素材卡 v2.2 的 17 列不一致'
        if not missing and not extra:
            detail += '：列集合相同但顺序不符'
        else:
            detail += '：缺失 %s，多余 %s' % (missing, extra)
        errors.append({'case_id': None, 'rule': 'V1', 'detail': detail})
        return errors, row_unverifiable, ok_rows

    # ---- V2：case_id 非空且全表唯一（重复的 id 全部列出）----
    id_lines = {}
    for lineno, row in enumerate(rows, start=2):
        cid = _s(row, 'case_id')
        if not cid:
            errors.append({'case_id': '#%d' % lineno, 'rule': 'V2', 'detail': 'case_id 为空'})
        else:
            id_lines.setdefault(cid, []).append(lineno)
    for cid, lines in id_lines.items():
        if len(lines) > 1:
            errors.append({'case_id': cid, 'rule': 'V2',
                           'detail': 'case_id 全表重复（行号 %s）' % lines})

    # ---- 逐行 V3–V19 ----
    for lineno, row in enumerate(rows, start=2):
        cid = _s(row, 'case_id') or '#%d' % lineno
        row_errors = []

        def err(rule, detail):
            row_errors.append({'case_id': cid, 'rule': rule, 'detail': detail})

        task_type = _s(row, 'task_type')
        if task_type not in ALLOWED_TASK_TYPES:
            err('V3', 'task_type=%r 非法（应属 retrieval|plan|both）' % task_type)

        prov = _s(row, 'exam_province')
        if prov != '福建':
            if prov == '江苏':
                err('V4', 'exam_province=江苏：本期不测（本地案例库无江苏案例，库内亦无江苏录取数据）')
            else:
                err('V4', 'exam_province=%r 非法（本期唯一合法值=福建）' % prov)

        year_raw = _s(row, 'admission_year')
        year = None
        try:
            year = int(year_raw)
        except ValueError:
            err('V5', 'admission_year 无法转 int（原值 %r）' % year_raw)
        if year is not None and year not in ALLOWED_YEARS:
            if year == 2022:
                err('V5', 'admission_year=2022：库无 2022 招生数据（素材卡 v2.1：2022 全弃用）')
            else:
                err('V5', 'admission_year=%d 非法（库内只有 2023/2024/2025）' % year)

        exam_type = _s(row, 'exam_type')
        if exam_type not in ALLOWED_EXAM_TYPES:
            err('V6', 'exam_type=%r 非法（GK|VE）' % exam_type)

        ct = _s(row, 'candidate_type')
        v7_unverifiable = False
        if year is not None and year in ALLOWED_YEARS and exam_type in ALLOWED_EXAM_TYPES:
            legal = valid_candidate_types(year, exam_type)
            if not legal:
                # §4.3：查得空集 ⇒ 该行 unverifiable，不得放行（不算 schema 错）。
                v7_unverifiable = True
                row_unverifiable.append({'case_id': cid, 'hit': None,
                                         'reason': '库内无 %d×%s 招生数据（candidate_type 合法集为空）'
                                                   % (year, exam_type)})
            elif ct not in legal:
                err('V7', 'candidate_type=%r 非法，库内合法值 %s（%d×%s，查库所得）'
                    % (ct, sorted(legal), year, exam_type))
        elif not ct:
            err('V7', 'candidate_type 为空（原值 %r）' % ct)

        gender = _s(row, 'gender')
        if gender not in ALLOWED_GENDERS:
            err('V8', 'gender=%r 非法（M|F）' % gender)

        score_raw = _s(row, 'score')
        score = None
        try:
            score = int(score_raw)
        except ValueError:
            err('V9', 'score 无法转 int（原值 %r）' % score_raw)
        if score is not None and score <= 0:
            err('V9', 'score 必须 > 0（原值 %r）' % score_raw)

        rank_raw = _s(row, 'rank')
        rank = None
        if rank_raw:
            try:
                rank = int(rank_raw)
                if rank <= 0:
                    raise ValueError
            except ValueError:
                err('V10', 'rank 须为空或正整数（原值 %r）' % rank_raw)
                rank = None

        opt = _s(row, 'optional_subjects')
        if exam_type == 'VE':
            if opt:
                err('V11', 'VE 的 optional_subjects 必须为空（原值 %r）' % opt)
        elif opt and not OPTIONAL_SUBJECTS_RE.match(opt):
            err('V11', 'optional_subjects=%r 不符合 [A-Z]{2}(,[A-Z]{2})*' % opt)

        if not _s(row, 'raw_demand'):
            err('V12', 'raw_demand 为空——核心列，空行等于没素材')

        expect_type = _s(row, 'expect_type')
        if expect_type not in ALLOWED_EXPECT_TYPES:
            err('V13', 'expect_type=%r 非法（hit|no_hit|free）' % expect_type)

        hits_raw = _s(row, 'expected_hits')
        hit_parts = []
        if expect_type == 'hit':
            if not hits_raw:
                err('V14', 'expect_type=hit 但 expected_hits 为空')
            for part in (p.strip() for p in hits_raw.split(';') if p.strip()):
                segs = part.split('|')
                if len(segs) != 3 or not all(s.strip() for s in segs):
                    err('V14', 'expected_hits 分项 %r 段数=%d（须为 院校|专业|年份，恰 2 个竖线且各段非空）'
                        % (part, len(segs)))
                    continue
                if year is not None and segs[2].strip() != str(year):
                    err('V16', 'expected_hits 分项年份 %r 与该行 admission_year=%d 不一致'
                        % (segs[2].strip(), year))
                    continue
                hit_parts.append(part)
        elif hits_raw:
            err('V15', 'expect_type=%r 非 hit 时 expected_hits 必须为空（原值 %r）'
                % (expect_type, hits_raw))

        if task_type in {'plan', 'both'} and not _s(row, 'plan_expect'):
            err('V17', 'task_type=%r 要求 plan_expect 非空' % task_type)

        if not _s(row, 'notes'):
            err('V18', 'notes 为空（素材卡 v2 起必填）')

        sid_raw = _s(row, 'existing_student_id')
        sid = None
        if sid_raw:
            try:
                sid = int(sid_raw)
                if sid <= 0:
                    raise ValueError
            except ValueError:
                err('V19', 'existing_student_id 无法转正整数（原值 %r）' % sid_raw)
                sid = None
            if sid is not None and not Student.objects.filter(pk=sid).exists():
                err('V19', '库内无此 consumer：existing_student_id=%d（只读校验，绝不创建）' % sid)

        errors.extend(row_errors)
        if not row_errors and not v7_unverifiable:
            ok_rows.append((cid, row, year, score, rank, sid, hits_raw, hit_parts, expect_type))

    return errors, row_unverifiable, ok_rows


def build_cases(ok_rows):
    """对通过 schema 的行做 expected_hits 反查，产出 EvalCase + unverifiable 明细。

    每条分项单独出结果（一行可能多条 ';' 分隔），报告能定位是哪条查空（§4.4）。
    """
    cases, unverifiable, resolved_parts = [], [], 0
    for cid, row, year, score, rank, sid, hits_raw, hit_parts, expect_type in ok_rows:
        union, row_unresolvable = set(), False
        for part in hit_parts:
            u, m, _y = (s.strip() for s in part.split('|'))
            ids = resolve_expected_hits(u, m, year, _s(row, 'candidate_type'))
            if ids:
                union.update(ids)
                resolved_parts += 1
            else:
                row_unresolvable = True
                unverifiable.append({'case_id': cid, 'hit': part, 'reason': '候选集为空'})
        if row_unresolvable and not union:
            pass  # 该行进不了候选集；仍保留 case 对象（ids=()），unverifiable 已记账
        cases.append(EvalCase(
            case_id=cid, task_type=_s(row, 'task_type'), exam_province=_s(row, 'exam_province'),
            admission_year=year, exam_type=_s(row, 'exam_type'),
            candidate_type=_s(row, 'candidate_type'), optional_subjects=_s(row, 'optional_subjects'),
            gender=_s(row, 'gender'), score=score, rank=rank, origin_area=_s(row, 'origin_area'),
            raw_demand=_s(row, 'raw_demand'), expect_type=expect_type, expected_hits=hits_raw,
            plan_expect=_s(row, 'plan_expect'), notes=_s(row, 'notes'),
            existing_student_id=sid,
            expected_admission_data_ids=tuple(sorted(union)),
        ))
    return cases, unverifiable, resolved_parts


def load_cases(path, strict=False):
    """CSV → 结构校验 → 反查候选集 → LoadResult（全程只读；词 §4.5 的加载主体）。"""
    header, rows = read_csv_rows(path)
    errors, row_unverifiable, ok_rows = validate_cases(header, rows)
    cases, hit_unverifiable, resolved_parts = build_cases(ok_rows)
    result = LoadResult(
        file=path, total=len(rows),
        schema_errors=errors,
        unverifiable=row_unverifiable + hit_unverifiable,
        cases=cases, rows=rows, strict=strict,
    )
    # resolved_parts 挂在实例上供报告计数（dataclass 外字段，动态挂载）
    result.resolved_parts = resolved_parts
    return result


def build_report(result):
    """报告 JSON 结构 = 词 §4.5（PM 逐字段核对，不得增删顶层键）。

    counts.resolved / counts.unverifiable 按「expected_hits 分项 + 行级 V7 空集」计数
    （示例中 hit=6 行、resolved=8 ⇒ 分项粒度自洽）；coverage 只统计、不去凑（§4.5 注）。
    """
    from datetime import datetime
    counts = {
        'hit': sum(1 for r in result.rows if _s(r, 'expect_type') == 'hit'),
        'no_hit': sum(1 for r in result.rows if _s(r, 'expect_type') == 'no_hit'),
        'free': sum(1 for r in result.rows if _s(r, 'expect_type') == 'free'),
        'resolved': getattr(result, 'resolved_parts', 0),
        'unverifiable': len(result.unverifiable),
    }
    coverage = {'province': {}, 'year': {}, 'exam_type': {}, 'task_type': {}}
    for r in result.rows:
        coverage['province'][_s(r, 'exam_province') or '(空)'] = \
            coverage['province'].get(_s(r, 'exam_province') or '(空)', 0) + 1
        y = _s(r, 'admission_year') or '(空)'
        coverage['year'][y] = coverage['year'].get(y, 0) + 1
        et = _s(r, 'exam_type') or '(空)'
        coverage['exam_type'][et] = coverage['exam_type'].get(et, 0) + 1
        tt = _s(r, 'task_type') or '(空)'
        coverage['task_type'][tt] = coverage['task_type'].get(tt, 0) + 1
    return {
        'file': result.file,
        'generated_at': datetime.now().astimezone().isoformat(timespec='seconds'),
        'total': result.total,
        'schema_errors': result.schema_errors,
        'unverifiable': result.unverifiable,
        'per_case': [{'case_id': c.case_id, 'n_expected_ids': len(c.expected_admission_data_ids),
                      'expect_type': c.expect_type, 'existing_student_id': c.existing_student_id,
                      'task_type': c.task_type} for c in result.cases],
        'counts': counts,
        'coverage': coverage,
    }
