"""仪表盘只读聚合接口（BE-W21-59）。

一次 GET 返回前端仪表盘全部栏目：指标、七段概览、考生进度、营收笔数、录取与最近方案。
只读：不做任何写操作、不读缓存、不触发 LLM。
"""
from rest_framework.authentication import SessionAuthentication
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from user_role.authentication import BearerTokenAuthentication
from workflow.models import Student, StudentProfile, ServiceOrder, Plan, Payment

# 七段固定顺序（key, label），与前端考生工作台逐字对齐
STAGE_DEFS = (
    ('enroll', '建档'),
    ('paid', '付费'),
    ('demand', '需求'),
    ('draft', '初稿'),
    ('final', '终稿'),
    ('delivery', '交付'),
    ('admission', '录取'),
)

REVENUE_ROLES = ('SA', 'IA')


def _visible_students(user):
    """角色可见的考生范围：SA 全部 / IA 排除 SA 名下 / CS 只见自己负责 / 其余为空。"""
    role = getattr(user, 'role', None)
    if user.is_superuser or role == 'SA':
        return Student.objects.all()
    if role == 'IA':
        from user_role.models import SystemUser
        sa_ids = SystemUser.objects.filter(role='SA').values_list('id', flat=True)
        return Student.objects.exclude(consultant__in=sa_ids)
    if role == 'CS':
        return Student.objects.filter(consultant=user)
    return Student.objects.none()


def _empty_payload():
    return {
        'available': False,
        'metrics': {
            'student_count': 0,
            'follow_up_count': 0,
            'final_plan_count': 0,
        },
        'stage_overview': [
            {'key': key, 'label': label, 'count': 0} for key, label in STAGE_DEFS
        ] + [{'key': 'completed', 'label': '已完成', 'count': 0}],
        'students': [],
        'revenue': None,
        'admissions': [],
        'recent_plans': [],
    }


def _student_info(row):
    """三个列表共用的考生信息字段（与工作台信息条一致）。"""
    return {
        'admission_year': row.get('admission_year'),
        'exam_type': row.get('exam_type'),
        'candidate_type': row.get('candidate_type'),
        'optional_subjects': row.get('optional_subjects'),
        'score': row.get('score'),
        'rank': row.get('rank'),
        'manual_eq_score': row.get('manual_eq_score'),
        'consultant_name': row.get('consultant__username'),
        'name': row.get('name'),
    }


def _has_text(value):
    return bool((value or '').strip())


def _has_optimal_plan(content):
    if not isinstance(content, dict):
        return False
    optimal = content.get('optimal_plan')
    return isinstance(optimal, list) and len(optimal) > 0


def _has_major_preference(preferences):
    if not isinstance(preferences, dict):
        return False
    major_preference = preferences.get('major_preference')
    return isinstance(major_preference, list) and len(major_preference) > 0


class DashboardSummaryView(APIView):
    """GET /workflow/api/dashboard/summary/ 仪表盘只读聚合。"""

    authentication_classes = [BearerTokenAuthentication, SessionAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        role = getattr(user, 'role', None)

        # AS 及未知角色：HTTP 200 空结构（前端只渲染问候区，不弹错误）
        if not (user.is_superuser or role in ('SA', 'IA', 'CS')):
            return Response(_empty_payload())

        student_rows = list(_visible_students(user).order_by('id').values(
            'id', 'name', 'admission_year', 'exam_type', 'candidate_type',
            'optional_subjects', 'score', 'rank', 'manual_eq_score',
            'consultant__username', 'final_admission_school', 'final_admission_major_name',
        ))
        student_ids = [row['id'] for row in student_rows]

        # 付费段：存在已付清订单
        paid_ids = set(ServiceOrder.objects.filter(
            student_id__in=student_ids,
            payment_status='PD',
        ).values_list('student_id', flat=True))

        # 需求段：档案存在且有原始需求或量化偏好
        demand_ids = set()
        for profile in StudentProfile.objects.filter(
            student_id__in=student_ids
        ).values('student_id', 'raw_demand', 'preferences'):
            if _has_text(profile['raw_demand']) or _has_major_preference(profile['preferences']):
                demand_ids.add(profile['student_id'])

        # 初稿/终稿/交付段：一次取全部方案后本地聚合
        draft_ids = set()
        final_ids = set()
        delivery_ids = set()
        for plan in Plan.objects.filter(student_id__in=student_ids).values(
            'student_id', 'content', 'is_final', 'last_exported_at'
        ):
            if _has_optimal_plan(plan['content']):
                draft_ids.add(plan['student_id'])
            if plan['is_final']:
                final_ids.add(plan['student_id'])
                if plan['last_exported_at'] is not None:
                    delivery_ids.add(plan['student_id'])

        stage_hits = {
            'enroll': set(),
            'paid': paid_ids,
            'demand': demand_ids,
            'draft': draft_ids,
            'final': final_ids,
            'delivery': delivery_ids,
            'admission': set(),
        }

        students_payload = []
        admissions_payload = []
        stage_b_counts = {key: 0 for key, _ in STAGE_DEFS}
        stage_b_counts['completed'] = 0
        for row in student_rows:
            student_id = row['id']
            enroll_done = (row['score'] is not None) or (
                row['exam_type'] == 'VE'
                and row['candidate_type'] == 'GS'
                and _has_text(row['manual_eq_score'])
            )
            admission_done = (
                _has_text(row['final_admission_school'])
                or _has_text(row['final_admission_major_name'])
            )
            if enroll_done:
                stage_hits['enroll'].add(student_id)
            if admission_done:
                stage_hits['admission'].add(student_id)

            stages = []
            next_label = None
            for key, label in STAGE_DEFS:
                done = student_id in stage_hits[key]
                stages.append({'key': key, 'label': label, 'done': done})
                if not done and next_label is None:
                    next_label = label

            students_payload.append(dict(
                _student_info(row),
                id=student_id,
                stages=stages,
                next_label=next_label,
            ))

            # 口径B：按第一个未完成的段归属，七段全完成归入 completed
            first_pending = next(
                (item['key'] for item in stages if not item['done']), 'completed'
            )
            stage_b_counts[first_pending] += 1

            if admission_done:
                admissions_payload.append(dict(
                    _student_info(row),
                    student_id=student_id,
                    student_name=row['name'],
                    school=(row['final_admission_school'] or '').strip(),
                    major=(row['final_admission_major_name'] or '').strip(),
                ))

        admissions_payload.sort(key=lambda item: item['student_id'], reverse=True)
        admissions_payload = admissions_payload[:10]

        revenue = None
        if user.is_superuser or role in REVENUE_ROLES:
            orders = ServiceOrder.objects.filter(student_id__in=student_ids)
            payments = Payment.objects.filter(order__student_id__in=student_ids)
            revenue = {
                'order_count': orders.count(),
                'paid_order_count': orders.filter(payment_status='PD').count(),
                'income_count': payments.filter(refund_of__isnull=True).count(),
                'refund_count': payments.filter(refund_of__isnull=False).count(),
            }

        name_map = {row['id']: row['name'] for row in student_rows}
        student_row_map = {row['id']: row for row in student_rows}
        recent_plans = []
        for plan in Plan.objects.filter(student_id__in=student_ids).order_by(
            '-created_at'
        )[:5].values(
            'id', 'student_id', 'name', 'type', 'is_final', 'last_exported_at', 'updated_at'
        ):
            row = student_row_map.get(plan['student_id'])
            info = _student_info(row) if row else {}
            recent_plans.append(dict(
                info,
                id=plan['id'],
                student_id=plan['student_id'],
                student_name=name_map.get(plan['student_id']),
                type=plan['type'],
                is_final=plan['is_final'],
                exported=plan['last_exported_at'] is not None,
                updated_at=plan['updated_at'].isoformat() if plan['updated_at'] else None,
                name=plan['name'],
            ))

        admission_ids = stage_hits['admission']
        return Response({
            'available': True,
            'metrics': {
                'student_count': len(student_rows),
                'follow_up_count': sum(
                    1 for row in student_rows if row['id'] not in admission_ids
                ),
                'final_plan_count': Plan.objects.filter(
                    student_id__in=student_ids, is_final=True
                ).count(),
            },
            'stage_overview': [
                {'key': key, 'label': label, 'count': stage_b_counts[key]}
                for key, label in STAGE_DEFS
            ] + [{'key': 'completed', 'label': '已完成',
                  'count': stage_b_counts['completed']}],
            'students': students_payload,
            'revenue': revenue,
            'admissions': admissions_payload,
            'recent_plans': recent_plans,
        })
