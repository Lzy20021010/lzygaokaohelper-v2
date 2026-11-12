from datetime import datetime, date
from rest_framework import serializers
from ..models import Student

class StudentSerializer(serializers.ModelSerializer):
    consultant_name = serializers.CharField(source='consultant.username', read_only=True)
    consultant_role = serializers.CharField(source='consultant.get_role_display', read_only=True)
    consultant_display = serializers.SerializerMethodField()
    exam_type_display = serializers.CharField(source='get_exam_type_display', read_only=True)
    candidate_type_display = serializers.SerializerMethodField()
    # W20-1：order_date 必须是可写字段。此前它被列入 read_only_fields，DRF 在
    # to_internal_value 阶段会把该键整条剔除 ⇒ validate() 里「未提供则取今天」的兜底
    # 对创建永远命中（落库恒为当天）、对更新则静默丢弃用户填的值。
    # required=False：PUT 全量更新未带该字段时不报 400，保持库中原值。
    order_date = serializers.DateField(required=False)
    
    class Meta:
        model = Student
        fields = '__all__'
        read_only_fields = ['id', 'consultant_name', 'consultant_role',
                           'consultant_display', 'exam_type_display', 'candidate_type_display']
    
    def get_candidate_type_display(self, obj):
        # 获取考生类别的显示名称
        return obj.get_candidate_type_display()

    def get_consultant_display(self, obj):
        # 生成咨询师显示文本：姓名 (用户名)
        if obj.consultant:
            name = obj.consultant.first_name or obj.consultant.last_name or obj.consultant.username
            username = obj.consultant.username
            if name and name != username:
                return f"{name} ({username})"
            return username
        return None

    def validate_mobile(self, value):
        # 验证手机号格式
        if value and not value.startswith('1'):
            raise serializers.ValidationError("请输入有效的中国大陆手机号码")
        return value
    
    def validate_consultant(self, value):
        # 验证负责咨询师不能是数据分析师
        if value and getattr(value, 'role', None) == 'AS':
            raise serializers.ValidationError('数据分析师不能作为考生的负责咨询师')
        return value
    
    def validate(self, attrs):
        # 获取考试类型和招生年份
        exam_type = attrs.get('exam_type', self.instance.exam_type if self.instance else 'GK')
        admission_year = attrs.get('admission_year', self.instance.admission_year if self.instance else datetime.now().year)
        candidate_type = attrs.get('candidate_type')
        optional_subjects = attrs.get('optional_subjects')

        # W20-1：创建且未提供 order_date 时兜底为今天（模型该字段必填，不兜底会 400）；更新未提供则保持原值
        if not self.instance and 'order_date' not in attrs:
            attrs['order_date'] = date.today()
        
        # 验证考生类别与考试类型、招生年份的匹配性
        if candidate_type:
            # 创建临时实例来获取有效的考生类别选项
            temp_student = Student(exam_type=exam_type, admission_year=admission_year)
            valid_choices = [choice[0] for choice in temp_student.get_candidate_type_choices()]
            
            if candidate_type not in valid_choices:
                exam_type_display = dict(Student.EXAM_TYPE_CHOICES).get(exam_type, exam_type)
                raise serializers.ValidationError(
                    f'考生类别 "{candidate_type}" 与考试类型 "{exam_type_display}" '
                    f'和招生年份 "{admission_year}" 不匹配'
                )
        
        # 修正：只有当考试类型或再选科目被显式更新时才验证
        if ('exam_type' in attrs or 'optional_subjects' in attrs) and exam_type == 'GK':
            self._validate_exam_subjects(exam_type, optional_subjects)
        
        return attrs

    # 验证考试类型与再选科目的关系
    def _validate_exam_subjects(self, exam_type, optional_subjects):
        if exam_type == 'VE':
            # 高职分类考试不允许选择再选科目（如果填写了）
            if optional_subjects:
                raise serializers.ValidationError({
                    'optional_subjects': '高职分类考试不允许选择再选科目'
                })
        elif exam_type == 'GK':
            # 普通高考：如果不填写再选科目，则跳过验证（可选字段）
            if not optional_subjects:
                return  # 允许为空
                
            # 但如果填写了，必须按原标准校验
            # 解析逗号分隔的科目
            subjects = [subj.strip() for subj in optional_subjects.split(',') if subj.strip()]
                
            # 验证是否选择了两门科目
            if len(subjects) != 2:
                raise serializers.ValidationError({
                    'optional_subjects': '普通高考必须且只能选择两门再选科目'
                })
                
            # 验证科目代码有效性
            valid_subjects = ['CH', 'BI', 'PO', 'GE']
            for subject in subjects:
                if subject not in valid_subjects:
                    raise serializers.ValidationError({
                        'optional_subjects': f'无效的再选科目代码：{subject}'
                    })
                
            # 验证科目不重复
            if len(set(subjects)) != 2:
                raise serializers.ValidationError({
                    'optional_subjects': '选择的再选科目不能重复'
                })

class StudentListSerializer(serializers.ModelSerializer):
    consultant_name = serializers.CharField(source='consultant.username', read_only=True)
    consultant_role = serializers.CharField(source='consultant.get_role_display', read_only=True)
    exam_type_display = serializers.CharField(source='get_exam_type_display', read_only=True)
    candidate_type_display = serializers.SerializerMethodField()
    
    class Meta:
        model = Student
        fields = ['id', 'name', 'gender', 'mobile', 'exam_type', 'exam_type_display',
                 'candidate_type', 'candidate_type_display', 'optional_subjects', 'score', 'rank',
                 'consultant', 'consultant_name', 'consultant_role', 'order_date', 'admission_year']
        read_only_fields = ['id']
    
    def get_candidate_type_display(self, obj):
        # 获取考生类别的显示名称
        return obj.get_candidate_type_display()