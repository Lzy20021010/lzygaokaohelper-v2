# -*- coding: utf-8 -*-
"""B 方案 BE-4：参考数据（ref_rank / ref_score）依据漂移检测与显式重算。

🔴 口径（规格 §二）：
   - 打开方案**不自动变**：本文件的 check 端点只比对 `ref_basis` 记录的依据与当前值，
     **不重算分数、不写库**，成本 O(1)。
   - 要变必须**有人点**：recalc 端点由用户显式触发，重算后压 `PlanSnapshot(reason='edit')`
     再写回 content，可回滚、可追溯。
   - `k_used` 是有效指纹：一分一段表或计划数据一变它就变。`ref_basis.k_used is None`
     （C 类迁移件、VE 考生）⇒ **跳过该因子**，不得据此判漂移。
"""
import copy
import logging

from django.db import transaction
from django.utils import timezone
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from core_data.services.ref_data import calc_ref_rank, calc_ref_score
from workflow.models import Plan, PlanSnapshot

logger = logging.getLogger(__name__)


def _pos_int(v):
    s = str(v).strip() if v is not None else ''
    if not s.isdigit():
        return None
    n = int(s)
    return n if n > 0 else None


def _current_basis(plan, student):
    """按**当前**考生档案与参数现算依据（不算行分数）。"""
    stat = {}
    student_rank = _pos_int(getattr(student, 'rank', None)) if student else None
    exam_type = str(student.exam_type) if student else None
    ctype = str(student.candidate_type) if student else None
    exam_year = _pos_int(getattr(student, 'admission_year', None)) if student else None
    k_used = None
    if student_rank is not None and exam_year is not None and exam_type == 'GK':
        calc_ref_rank(0, student_rank, exam_type, ctype, exam_year, 'rank', stats=stat)
        k_used = stat.get('k_used')
    return {
        'student_rank': student_rank,
        'exam_type': exam_type,
        'candidate_type': ctype,
        'data_year': exam_year,
        'k_used': k_used,
    }


class RefBasisCheckView(APIView):
    """GET /workflow/api/plans/<pk>/ref-basis-check/

    返回 {'drifted': bool, 'reasons': [...], 'stored': {...}, 'current': {...}}。
    🔴 只读，不写库，不改 content。
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        plan = Plan.objects.filter(pk=pk).first()
        if plan is None:
            return Response({'success': False, 'message': '方案不存在'},
                            status=status.HTTP_404_NOT_FOUND)
        content = plan.content or {}
        stored = content.get('ref_basis')
        if not isinstance(stored, dict) or not stored:
            return Response({
                'success': True, 'drifted': False, 'reasons': [],
                'stored': None, 'current': None,
                'message': '该方案尚未记录计算依据，不做漂移判断',
            })

        student = plan.student
        current = _current_basis(plan, student)
        reasons = []
        for key in ('student_rank', 'exam_type', 'candidate_type', 'data_year'):
            if stored.get(key) != current.get(key):
                reasons.append('%s: %r -> %r' % (key, stored.get(key), current.get(key)))
        # 🔴 k_used 为 None 时跳过（C 类迁移件 / VE 考生）
        if stored.get('k_used') is not None and current.get('k_used') is not None:
            if abs(float(stored['k_used']) - float(current['k_used'])) > 1e-6:
                reasons.append('k_used: %r -> %r' % (stored['k_used'], current['k_used']))

        return Response({
            'success': True,
            'drifted': bool(reasons),
            'reasons': reasons,
            'stored': stored,
            'current': current,
            'schema_version': stored.get('schema_version'),
        })


class RefRecalcView(APIView):
    """POST /workflow/api/plans/<pk>/recalc-ref/

    按当前档案与参数重算所有行的 ref_rank / ref_score，压快照后写回。
    🔴 必须用户显式调用；不存在自动触发路径。
    """

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        plan = Plan.objects.filter(pk=pk).first()
        if plan is None:
            return Response({'success': False, 'message': '方案不存在'},
                            status=status.HTTP_404_NOT_FOUND)
        content = copy.deepcopy(plan.content or {})
        rows = content.get('optimal_plan') or []
        if not rows:
            return Response({'success': False, 'message': '方案无志愿行，无可重算内容'},
                            status=status.HTTP_400_BAD_REQUEST)

        student = plan.student
        current = _current_basis(plan, student)
        exam_year = current.get('data_year')
        exam_type = current.get('exam_type')
        if exam_year is None or exam_type is None:
            return Response({'success': False, 'message': '考生档案缺少年份或科类，无法重算'},
                            status=status.HTTP_400_BAD_REQUEST)

        from core_data.services.ref_data import load_year_data
        from core_data.models import AdmissionMajorCode

        stat = {}
        if current.get('student_rank') is not None and exam_type == 'GK':
            calc_ref_rank(0, current['student_rank'], exam_type,
                          current.get('candidate_type'), exam_year, 'rank', stats=stat)
        k_now = stat.get('k_used')

        changed = 0
        for row in rows:
            if not isinstance(row, dict):
                continue
            am_id = row.get('admission_major_id')
            if not am_id:
                continue
            am = (AdmissionMajorCode.objects
                  .filter(id=am_id)
                  .select_related('admission_code').first())
            if am is None:
                continue
            ctype = str(am.candidate_type)
            d_prev = load_year_data(am, exam_year - 1)
            new_rank = calc_ref_rank(
                (d_prev or {}).get('admission_rank'), current.get('student_rank'),
                exam_type, ctype, exam_year, 'rank')
            new_score = calc_ref_score(new_rank, exam_type, ctype, exam_year)
            if new_score is None:
                new_rank = None   # M5：ref_rank/ref_score 同生共死（分段表覆盖不到 ⇒ 成对落 null）
            if row.get('ref_rank') != new_rank or row.get('ref_score') != new_score:
                row['ref_rank'] = new_rank
                row['ref_score'] = new_score
                changed += 1

        new_basis = dict(current)
        new_basis.update({
            'schema_version': 2,
            'k_used': k_now,
            'calc_at': timezone.now().isoformat(),
            'source': 'recalc',
        })
        content['optimal_plan'] = rows
        content['ref_basis'] = new_basis

        with transaction.atomic():
            # 🔴 与 PlanDetailView.perform_update 同构：先压旧 content，再写新
            PlanSnapshot.objects.create(plan=plan, content=plan.content, reason='edit')
            Plan.objects.filter(pk=plan.pk).update(content=content)

        logger.info('ref-recalc', extra={'plan_id': plan.pk, 'changed_rows': changed,
                                         'user': getattr(request.user, 'username', None)})
        return Response({
            'success': True,
            'changed_rows': changed,
            'total_rows': len(rows),
            'ref_basis': new_basis,
        }, status=status.HTTP_200_OK)
