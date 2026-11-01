"""M4-3-OC-9b：按 ExamParamCalculator.derive() 重算考情参数并落库（不覆盖已审定值）。

用法：
    python manage.py derive_exam_params                               # 全组合全年份
    python manage.py derive_exam_params --year 2026                   # 指定年份（全组合）
    python manage.py derive_exam_params --exam-type GK --candidate-type WL --year 2026
    python manage.py derive_exam_params --year 2026 --allow-ref-fallback
    python manage.py derive_exam_params --year 2026 --dry-run
"""

import json

from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from ai_analysis.services.ExamParamCalculator import (
    ExamParamCalculator,
    S_COMPUTED,
    S_NEEDS_MARK,
    S_MANUAL,
    S_UNAVAILABLE,
    S_NOT_NEEDED,
)
from workflow.models import ExamYearParam

# 组合与年份：模块级常量，便于 9c 之后扩展（词 §5.2）。
COMBOS = [
    ('GK', 'WL'), ('GK', 'LS'),
    ('VE', 'GS'),
]
YEARS = (2023, 2024, 2025, 2026)

# derive() 六态 -> 模型三态（词 M-2 硬约束：status 三态 auto/needs_mark/reviewed）
#   computed    -> auto        （9a 算出）
#   needs_mark  -> needs_mark  （待人工审定）
#   manual      -> needs_mark  （必须顾问判断 -> 待人工审定）
#   unavailable -> needs_mark  （数据缺失 -> 待人工审定）
#   not_needed / existing 不进入 params 落库
_STATUS_MAP = {
    S_COMPUTED: ExamYearParam.STATUS_AUTO,
    S_NEEDS_MARK: ExamYearParam.STATUS_NEEDS_MARK,
    S_MANUAL: ExamYearParam.STATUS_NEEDS_MARK,
    S_UNAVAILABLE: ExamYearParam.STATUS_NEEDS_MARK,
}

# API-R4：put_na() 写「不适用」键时使用的固定 source。
# --prune-only 用它区分「该考试类型不适用」（清理目标）与 derive() 里既有的
# second_round_plan_delta（规格 §二 #7「本笔不需要」，不清理）。
NA_SOURCE = '不适用'


def _model_status(entry):
    """derive entry status -> 模型三态；未知/缺失回退 auto（词 §5.3 的 `or 'auto'` 兜底）。"""
    return _STATUS_MAP.get(entry.get('status')) or ExamYearParam.STATUS_AUTO


def _snapshot(report, key):
    """行级冗余存组级诊断（词 §3.1）：原样存、禁裁剪。"""
    return {
        'generated_at': report['meta'].get('generated_at'),
        'entry': report['params'].get(key),
        'diag': report.get('diag') or {},
        'bench': report.get('bench') or [],
        'missing': report.get('missing') or [],
    }


class Command(BaseCommand):
    help = '按 ExamParamCalculator.derive() 重算考情参数并落库（不覆盖已审定值）'

    def add_arguments(self, parser):
        parser.add_argument('--exam-type', choices=['GK', 'VE'], default=None)
        parser.add_argument('--candidate-type', default=None)
        parser.add_argument('--year', type=int, default=None)
        parser.add_argument('--ref-year', type=int, default=None)
        parser.add_argument('--allow-ref-fallback', action='store_true', default=False)
        parser.add_argument('--dry-run', action='store_true', default=False)
        parser.add_argument('--prune-only', action='store_true', default=False,
                            help='只删除「不适用」键的存量记录，不写任何值（清理空壳用）')

    def handle(self, *args, **options):
        exam_type = options['exam_type']
        candidate_type = options['candidate_type']
        year = options['year']
        ref_year = options['ref_year']
        allow_ref_fallback = options['allow_ref_fallback']
        dry_run = options['dry_run']
        prune_only = options['prune_only']

        if exam_type and candidate_type:
            combos = [(exam_type, candidate_type)]
        elif exam_type:
            combos = [c for c in COMBOS if c[0] == exam_type]
        elif candidate_type:
            combos = [c for c in COMBOS if c[1] == candidate_type]
        else:
            combos = COMBOS
        years = (year,) if year is not None else YEARS

        for et, ct in combos:
            for y in years:
                self._run_combo(et, ct, y, ref_year, allow_ref_fallback, dry_run, prune_only)

    def _run_combo(self, exam_type, candidate_type, year, ref_year, allow_ref_fallback, dry_run,
                   prune_only=False):
        report = ExamParamCalculator.derive(exam_type, candidate_type, year,
                                            ref_year=ref_year,
                                            allow_ref_fallback=allow_ref_fallback)

        stats = {'created': 0, 'updated': 0, 'protected': 0, 'dry_run': 0, 'deleted': 0}

        if prune_only:
            self._prune(report, exam_type, candidate_type, year, dry_run, stats)
            self._emit_summary(exam_type, candidate_type, year, stats, dry_run)
            return

        for key, entry in report['params'].items():          # 动态遍历，禁硬编码 15 键
            if entry.get('status') == S_NOT_NEEDED:          # 🔴 API-R4：不适用键不落库
                continue
            snap = _snapshot(report, key)
            calc_fields = {
                'source': entry.get('source') or '',
                'formula': entry.get('formula') or '',
                'reason': entry.get('reason') or '',
                'alt': entry.get('alt'),
                'source_year': entry.get('source_year'),
                'fallback': bool(entry.get('fallback', False)),
                'calc_snapshot': snap,
            }

            if dry_run:
                stats['dry_run'] += 1
                continue

            with transaction.atomic():
                obj, created = ExamYearParam.objects.select_for_update().get_or_create(
                    exam_type=exam_type, candidate_type=candidate_type,
                    admission_year=year, param_key=key,
                    defaults={
                        'status': _model_status(entry),
                        'suggested_value': entry.get('value'),
                        **calc_fields,
                    },
                )
                if created:
                    stats['created'] += 1
                    continue

                if obj.status == ExamYearParam.STATUS_REVIEWED:
                    # M-4：只动算值侧（suggested_value 允许变），审定侧逐字不动
                    ExamYearParam.objects.filter(pk=obj.pk).update(
                        suggested_value=entry.get('value'),
                        updated_at=timezone.now(),
                        **calc_fields,
                    )
                    stats['protected'] += 1
                else:
                    # auto / needs_mark：全量跟随重算
                    ExamYearParam.objects.filter(pk=obj.pk).update(
                        status=_model_status(entry),
                        suggested_value=entry.get('value'),
                        updated_at=timezone.now(),
                        **calc_fields,
                    )
                    stats['updated'] += 1

        self._emit_summary(exam_type, candidate_type, year, stats, dry_run)

    def _prune(self, report, exam_type, candidate_type, year, dry_run, stats):
        """只删「不适用」键的存量行（清理空壳）；键集合由 derive() 现算，禁硬编码键名。

        🔴 判别用 put_na() 的固定 source（NA_SOURCE）：derive() 里另一个 not_needed 键
           second_round_plan_delta（规格 §二 #7「本笔不需要」）不在清理范围。
        🔴 只删不写：不碰任何 suggested_value / source / formula（零副作用）。
        🔴 reviewed 记录永不删除，命中计入 protected。
        """
        na_keys = [k for k, e in (report.get('params') or {}).items()
                   if e.get('status') == S_NOT_NEEDED and e.get('source') == NA_SOURCE]
        base = ExamYearParam.objects.filter(
            exam_type=exam_type, candidate_type=candidate_type,
            admission_year=year, param_key__in=na_keys)
        stats['protected'] += base.filter(status=ExamYearParam.STATUS_REVIEWED).count()
        qs = base.exclude(status=ExamYearParam.STATUS_REVIEWED)
        matched = qs.count()
        if dry_run:
            stats['deleted'] += matched      # dry-run：记「将删数」，便于清理前对数
            stats['dry_run'] += matched
            return
        stats['deleted'] += qs.delete()[0]

    def _emit_summary(self, exam_type, candidate_type, year, stats, dry_run):
        summary = {
            'exam_type': exam_type,
            'candidate_type': candidate_type,
            'year': year,
            'created': stats['created'],
            'updated': stats['updated'],
            'protected': stats['protected'],
            'deleted': stats['deleted'],
        }
        if dry_run:
            summary['dry_run_rows'] = stats['dry_run']
        self.stdout.write(json.dumps(summary, ensure_ascii=False, separators=(',', ':')))