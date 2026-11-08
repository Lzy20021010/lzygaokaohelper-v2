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
            'source',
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

    # 🔴 UAT-P[3]（Lzy 2026-11-08）：审定值必须为数值（可正可负、可小数、可为零），禁空。
    #    allow_null=False ⇒ 传 null 序列化阶段直接 400；字符串/布尔由视图层类型精判。
    value = serializers.JSONField(required=True, allow_null=False)
    note = serializers.CharField(required=False, allow_blank=True, default='')