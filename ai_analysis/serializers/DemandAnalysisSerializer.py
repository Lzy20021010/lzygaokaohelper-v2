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
    batch = serializers.CharField(required=False, default='ZK', help_text="报考批次：BK 本科批／ZK 专科批（ZT 专科提前批由计划侧标记，当前不作为分析入口）")
    force = serializers.BooleanField(required=False, default=False,
                                     help_text="主动重跑：跳过需求分析结果缓存")

    def validate(self, attrs):
        from workflow.models import Student
        from ai_analysis.services.BatchResolver import assert_batch_allowed

        batch = attrs.get('batch') or 'ZK'
        student = Student.objects.filter(pk=attrs.get('student_id')).first()
        if student is not None:
            try:
                assert_batch_allowed(student, batch)
            except ValueError as exc:
                raise serializers.ValidationError({'batch': [str(exc)]})
        return attrs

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
    cat = serializers.CharField(help_text="专业大类名称")
    sub = serializers.CharField(help_text="专业小类名称", allow_blank=True)
    lvl = serializers.CharField(help_text="匹配级别：EX/SC/CA")
    pri = serializers.IntegerField(help_text="优先级")
    conf = serializers.FloatField(help_text="置信度 (0-1)")


class RegionPreferenceSerializer(serializers.Serializer):
    prv = serializers.CharField(help_text="省份", allow_null=True)
    cty = serializers.CharField(help_text="城市", allow_null=True)
    lvl = serializers.CharField(help_text="匹配级别：PV/CI")
    pri = serializers.IntegerField(help_text="优先级")
    rsn = serializers.CharField(help_text="原因")
    scope = serializers.CharField(required=False, allow_null=True, allow_blank=True,
                                  help_text="相对语义：IN 省内 / OUT 省外 / ANY 均可；具体地名为 null")


class DimPrefSerializer(serializers.Serializer):
    school_nature = serializers.ListField(child=serializers.CharField(), help_text="办学性质 PU/PR/SF/HM/OB")
    school_level = serializers.ListField(child=serializers.CharField(), help_text="办学层次，可多选 UG/JC")
    school_category = serializers.ListField(child=serializers.CharField(), help_text="院校类别 98/21/DF，仅参考")
    candidate_categories = serializers.ListField(child=serializers.CharField(), help_text="招生类别")
    tuition_max = serializers.IntegerField(allow_null=True, help_text="收费标准上限（元/年）")
    career_goal = serializers.ListField(child=serializers.CharField(), help_text="职业目标，可多选 EM/PG/CS/EN/SA/UB")
    special_req = serializers.ListField(child=serializers.CharField(), help_text="特殊要求，仅参考")
    other = serializers.ListField(child=serializers.CharField(), help_text="其他，仅参考")


class MetadataSerializer(serializers.Serializer):
    time = serializers.DateTimeField(help_text="分析时间")
    model = serializers.CharField(help_text="使用的模型")
    len = serializers.IntegerField(help_text="文本长度")
    src = serializers.CharField(help_text="数据来源：QW/BT/RULE")
    admission_year = serializers.IntegerField(help_text="招生年份")
    map_version = serializers.CharField(required=False, allow_blank=True, help_text="映射版本")
    batch = serializers.CharField(required=False, allow_blank=True)


class DemandAnalysisResponseSerializer(serializers.Serializer):
    major_preference = serializers.ListField(child=MajorPreferenceSerializer(), help_text="专业偏好")
    region_preference = serializers.ListField(child=RegionPreferenceSerializer(), help_text="地域偏好")
    dim_pref = DimPrefSerializer(help_text="候选维度偏好")
    metadata = MetadataSerializer(help_text="分析元数据")
    dropped = serializers.ListField(child=serializers.DictField(), required=False, help_text="未入目录被剔除的条目")
    catalog_unverified = serializers.BooleanField(required=False, help_text="专业名未经目录校验（仅本科批）")
    conflicts = serializers.ListField(child=serializers.DictField(), required=False,
                                      help_text="语义矛盾提示（只提示不阻断，可为空数组）")
