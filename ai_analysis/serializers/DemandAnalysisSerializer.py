from rest_framework import serializers

class DemandAnalysisRequestSerializer(serializers.Serializer):
    student_id = serializers.IntegerField(
        required=True,
        help_text="学生 ID"
    )
    text = serializers.CharField(
        required=True,
        max_length=2000,
        help_text="原始需求文本",
        style={'base_template': 'textarea.html'}
    )
    admission_year = serializers.IntegerField(
        required=False,
        min_value=2020,
        max_value=2035,
        help_text="招生年份（可选，不填则自动识别）"
    )

    def validate_text(self, value):
        # 验证文本内容
        if not value or len(value.strip()) < 5:
            raise serializers.ValidationError("需求文本太短，请至少输入 5 个字符")
        if len(value) > 2000:
            raise serializers.ValidationError("需求文本太长，请控制在 2000 字符以内")
        return value.strip()

    def validate_student_id(self, value):
        # 验证学生 ID
        if value <= 0:
            raise serializers.ValidationError("学生 ID 必须为正整数")
        return value


class MajorPreferenceSerializer(serializers.Serializer):
    name = serializers.CharField(help_text="专业名称")
    cat = serializers.CharField(help_text="专业大类代码")
    lvl = serializers.CharField(help_text="匹配级别：EX/CA/KY")
    pri = serializers.IntegerField(help_text="优先级")
    conf = serializers.FloatField(help_text="置信度 (0-1)")


class RegionPreferenceSerializer(serializers.Serializer):
    prv = serializers.CharField(help_text="省份", allow_null=True)
    cty = serializers.CharField(help_text="城市", allow_null=True)
    lvl = serializers.CharField(help_text="匹配级别：PR/CI")
    pri = serializers.IntegerField(help_text="优先级")
    rsn = serializers.CharField(help_text="原因")


class ExamCategorySerializer(serializers.Serializer):
    type = serializers.CharField(help_text="考试类型：GK/VE")
    category = serializers.CharField(help_text="考生类别代码")
    lvl = serializers.CharField(help_text="匹配级别：EX/KY")
    conf = serializers.FloatField(help_text="置信度")
    admission_year = serializers.IntegerField(help_text="招生年份")
    map_version = serializers.CharField(help_text="映射版本：before_2027/after_2027")


class ScoreRequirementSerializer(serializers.Serializer):
    exp_score = serializers.IntegerField(help_text="期望分数", allow_null=True)
    exp_rank = serializers.IntegerField(help_text="期望位次", allow_null=True)
    score_range = serializers.DictField(
        help_text="分数范围",
        allow_null=True,
        child=serializers.IntegerField()
    )


class ConstraintRequirementSerializer(serializers.Serializer):
    tuition_pref = serializers.CharField(help_text="学费偏好：NA/LF/HT")
    tuition_max = serializers.IntegerField(help_text="最高学费", allow_null=True)
    target_region_only = serializers.BooleanField(help_text="是否只考虑定向地区")


class MetadataSerializer(serializers.Serializer):
    time = serializers.DateTimeField(help_text="分析时间")
    model = serializers.CharField(help_text="使用的模型")
    len = serializers.IntegerField(help_text="文本长度")
    src = serializers.CharField(help_text="数据来源：QW/BT/RULE")
    admission_year = serializers.IntegerField(help_text="招生年份")
    map_version = serializers.CharField(help_text="映射版本")


class DemandAnalysisResponseSerializer(serializers.Serializer):
    # 基础偏好
    major_preference = serializers.ListField(
        child=MajorPreferenceSerializer(),
        help_text="专业偏好列表"
    )
    region_preference = serializers.ListField(
        child=RegionPreferenceSerializer(),
        help_text="地域偏好列表"
    )
    sch_type = serializers.CharField(
        help_text="学校类型",
        allow_null=True
    )
    career_goal = serializers.CharField(
        help_text="职业目标",
        allow_null=True
    )

    # 详细要求
    score_req = ScoreRequirementSerializer(
        help_text="分数要求",
        allow_null=True
    )
    special_req = serializers.ListField(
        child=serializers.CharField(),
        help_text="特殊要求列表"
    )
    risk_tol = serializers.CharField(help_text="风险承受能力")

    # 考试类别和约束
    exam_category = ExamCategorySerializer(
        help_text="考试类别",
        allow_null=True
    )
    constraint_req = ConstraintRequirementSerializer(help_text="约束条件")

    # 元数据
    metadata = MetadataSerializer(help_text="分析元数据")