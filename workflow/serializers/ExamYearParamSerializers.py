from rest_framework import serializers
from workflow.models import ExamYearParam


class ExamYearParamSerializer(serializers.ModelSerializer):
    """读：支撑审定界面「不盲签」所需的全部依据。"""

    # 🔴 reviewed_by 可为 NULL ⇒ 必须用 MethodField。
    #    写成 CharField(source='reviewed_by.username') 在未审定行上会抛 AttributeError
    reviewed_by_name = serializers.SerializerMethodField()
    # 🔴 effective_value 是 model 的 @property，不在 _meta.get_fields() 里 ⇒
    #    不显式声明却放进 Meta.fields 会直接 ImproperlyConfigured（B 段已定义该 property）
    effective_value = serializers.ReadOnlyField()
    combo = serializers.SerializerMethodField()

    class Meta:
        model = ExamYearParam
        fields = (
            'id', 'exam_type', 'candidate_type', 'admission_year', 'param_key',
            'status',
            'suggested_value', 'reviewed_value', 'effective_value',
            'source', 'formula', 'reason', 'source_year', 'fallback', 'alt',
            'calc_snapshot',
            'reviewed_by', 'reviewed_by_name', 'reviewed_at', 'note',
            'created_at', 'updated_at',
            'combo',
        )
        read_only_fields = fields

    def get_reviewed_by_name(self, obj):
        return obj.reviewed_by.username if obj.reviewed_by_id else None

    def get_combo(self, obj):
        return {
            'exam_type': obj.exam_type,
            'candidate_type': obj.candidate_type,
            'admission_year': obj.admission_year,
        }


class ExamYearParamReviewSerializer(serializers.Serializer):
    """写：审定单个参数。🔴 只收 value + note，不收 param_key（id 已唯一确定）。"""

    value = serializers.JSONField(required=True, allow_null=True)
    note = serializers.CharField(required=False, allow_blank=True, default='')