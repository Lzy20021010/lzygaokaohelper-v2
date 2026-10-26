from rest_framework import generics
from rest_framework.response import Response
from django.db.models import Count, Q
from . import BaseWorkflowView
from ..models import ExamYearParam
from ..serializers.ExamYearParamSerializers import ExamYearParamSerializer
from ..permissions import WorkflowAccessPermission


class ExamYearParamListView(BaseWorkflowView, generics.ListAPIView):
    """
    GET /workflow/api/exam-params/?exam_type=&candidate_type=&admission_year=&status=
    列表（含 calc_snapshot 摘要与 params 明细）。CS/IA/SA 可读；AS 由 permission 拒绝。
    """
    serializer_class = ExamYearParamSerializer
    permission_classes = [WorkflowAccessPermission]        # 🔴 只此一个，见 T-1

    def get_queryset(self):
        qs = ExamYearParam.objects.select_related('reviewed_by').all()
        p = self.request.query_params
        if p.get('exam_type'):
            qs = qs.filter(exam_type=p['exam_type'])
        if p.get('candidate_type'):
            qs = qs.filter(candidate_type=p['candidate_type'])
        if p.get('admission_year'):
            qs = qs.filter(admission_year=p['admission_year'])
        if p.get('status'):
            qs = qs.filter(status=p['status'])
        if p.get('param_key'):
            qs = qs.filter(param_key=p['param_key'])
        return qs

    def list(self, request, *args, **kwargs):
        qs = self.get_queryset()
        rows = self.get_serializer(qs, many=True).data

        # combos：始终基于**全表**统计，供前端渲染「考试类型×科类×年份」选择器
        combos = list(
            ExamYearParam.objects.values('exam_type', 'candidate_type', 'admission_year')
            .annotate(total=Count('id'),
                      n_auto=Count('id', filter=Q(status='auto')),
                      n_needs_mark=Count('id', filter=Q(status='needs_mark')),
                      n_reviewed=Count('id', filter=Q(status='reviewed')))
            .order_by('exam_type', 'candidate_type', '-admission_year')
        )

        return Response({
            'count': len(rows),
            'combos': combos,
            'results': rows,
        })