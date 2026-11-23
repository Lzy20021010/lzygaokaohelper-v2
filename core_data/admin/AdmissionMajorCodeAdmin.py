from django import forms
from django.templatetags.static import static
from core_data.admin import BaseImportAdmin
from core_data.resources import AdmissionMajorCodeResource
from core_data.filters import *
from datetime import datetime
from common.province import PROVINCE_CHOICES
from types import SimpleNamespace
from core_data.models import AdmissionMajorCode, AdmissionMajorGroup
from core_data.models.AdmissionCodeModel import BATCH_CHOICES
from core_data.models.AdmissionMajorGroupModel import subject_display

class AdmissionMajorCodeAdmin(BaseImportAdmin):
    list_display = [
        'province_display',
        'admission_year_display',
        'exam_type_display',
        'candidate_type_display',
        'batch_display',
        'project_code_display',
        'project_name_display',
        'major_group_display',
        'subject_requirement_display',
        'major_code',
        'major',
        'major_direction',
        'target_region'
    ]
    list_filter = [
        AMCProvinceFilter,
        AMCYearFilter,
        AMCExamTypeFilter,
        AMCCandidateTypeFilter,
        AMCBatchFilter,
        AMCMajorGroupCodeFilter,
        AMCSubjectRequirementFilter,
        AMCUniversitySchoolNatureFilter,
        AMCUniversityEducationLevelFilter,
        AMCUniversityRegionFilter,
        AMCUniversityRegionTypeFilter,
        AMCUniversityCityTypeFilter,
        AMCMajorCategoryFilter,
        AMCSubCategoryFilter,
    ]
    search_fields = [
        'candidate_type',
        'admission_code__project_name',
        'major__major_name',
        'major_direction',
        'target_region',
        'admission_code__project_code',
        'major_code',
        'major_group__group_code'
    ]

    # 排除虚拟字段
    exclude = ['admission_year', 'exam_type']
    # 定义关联字段
    raw_id_fields = ['major']
    # 定义导入资源
    resource_classes = [AdmissionMajorCodeResource]

    # 定义显示字段的方法
    def province_display(self, obj):
        if obj and obj.admission_code:
            return obj.admission_code.get_province_display()
        return "-"
    province_display.short_description = '招生省份'

    # 只读模式下 readonly_fields 走 admin 方法（obj 无 province 属性）
    def province(self, obj):
        return self.province_display(obj)
    province.short_description = '招生省份'

    def admission_year_display(self, obj):
        return obj.admission_code.admission_year
    admission_year_display.short_description = '招生年份'
    def exam_type_display(self, obj):
        return obj.admission_code.get_exam_type_display()
    exam_type_display.short_description = '考试类型'
    def candidate_type_display(self, obj):
        return self.get_candidate_type_display(obj)
    candidate_type_display.short_description = '考生类别'
    def project_code_display(self, obj):
        return obj.admission_code.project_code
    project_code_display.short_description = '招生院校（项目）代码'
    def project_name_display(self, obj):
        return obj.admission_code.project_name
    project_name_display.short_description = '招生院校（项目）名称'

    # 添加虚拟字段的显示方法（用于只读模式）
    def admission_year(self, obj):
        if obj and obj.admission_code:
            return obj.admission_code.admission_year
        return "-"
    admission_year.short_description = "招生年份"
    def exam_type(self, obj):
        if obj and obj.admission_code:
            return obj.admission_code.get_exam_type_display()
        return "-"
    exam_type.short_description = "考试类型"
    def candidate_type(self, obj):
        return self.get_candidate_type_display(obj)
    candidate_type.short_description = "考生类别"

    def batch_display(self, obj):
        if not obj:
            return "-"
        return dict(BATCH_CHOICES).get(obj.batch, obj.batch or '-')
    batch_display.short_description = '招生批次'

    def major_group_display(self, obj):
        if obj and obj.major_group_id:
            return obj.major_group.group_code
        return '-'
    major_group_display.short_description = '专业组代号'

    def subject_requirement_display(self, obj):
        if obj and obj.major_group_id:
            return subject_display(obj.major_group.subject_requirement) or '-'
        return '-'
    subject_requirement_display.short_description = '再选科目'

    def get_ordering(self, request):
        """
        自定义排序规则：
        1. 按招生年份升序
        2. 按考试类型升序
        3. 按项目代码升序
        4. 按专业代码升序
        """
        return [
            'admission_code__admission_year',
            'admission_code__exam_type',
            '-candidate_type',
            'admission_code__project_code',
            'major_code'
        ]

    # 使用自定义的显示方法替代模型字段
    def get_list_display(self, request):
        return [
            'province_display',
            'admission_year_display',
            'exam_type_display',
            'get_candidate_type_display',
            'batch_display',
            'project_code_display',
            'project_name_display',
            'major_group_display',
            'subject_requirement_display',
            'major_code',
            'major',
            'major_direction',
            'target_region'
        ]
    # 自定义考生类别显示方法
    def get_candidate_type_display(self, obj):
        if obj:
            try:
                # 使用模型的动态方法获取选择项
                choices = obj.get_candidate_type_choices()
                choice_dict = dict(choices)
                display_name = choice_dict.get(obj.candidate_type, obj.candidate_type)
                return display_name
            except Exception as e:
                return obj.candidate_type
        return "-"
    get_candidate_type_display.short_description = '考生类别'
    
    def get_exclude(self, request, obj=None):
        # province 为不落库虚拟字段：仅从 modelform 工厂排除，类属性 exclude 保持原样
        exclude = list(super().get_exclude(request, obj) or [])
        if 'province' not in exclude:
            exclude.append('province')
        return exclude

    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)

        is_readonly = obj and not self.has_change_permission(request, obj)

        province_value = (
            (request.POST.get('province') if request.method == 'POST' else None)
            or (obj.admission_code.province if obj and obj.admission_code else None)
            or 'FJ'
        )
        year_value = (
            (request.POST.get('admission_year') if request.method == 'POST' else None)
            or (obj.admission_code.admission_year if obj and obj.admission_code else datetime.now().year)
        )
        exam_type_value = (
            (request.POST.get('exam_type') if request.method == 'POST' else None)
            or (obj.admission_code.exam_type if obj and obj.admission_code else 'GK')
        )
        batch_value = (
            (request.POST.get('batch') if request.method == 'POST' else None)
            or (obj.batch if obj else '')
            or 'ZK'
        )

        # 招生省份（虚拟字段）
        if is_readonly:
            form.base_fields['province'] = forms.CharField(
                label='招生省份',
                initial=(obj.admission_code.get_province_display()
                         if obj and obj.admission_code else ''),
                widget=forms.TextInput(attrs={'readonly': 'readonly'}),
                required=False
            )
        else:
            form.base_fields['province'] = forms.ChoiceField(
                label='招生省份',
                choices=PROVINCE_CHOICES,
                required=True,
                widget=forms.Select()
            )
            form.base_fields['province'].initial = province_value

        # 招生年份（虚拟字段，需求 [4](1)：必填）
        form.base_fields['admission_year'] = forms.IntegerField(
            label='招生年份',
            required=not is_readonly,
            initial=year_value,
            widget=forms.NumberInput(attrs={'min': 2022, 'max': datetime.now().year}),
        )

        # 考试类型（虚拟字段，需求 [4](1)：必填；江苏不设高职分类）
        if is_readonly:
            form.base_fields['exam_type'] = forms.CharField(
                label='考试类型',
                initial=obj.admission_code.get_exam_type_display() if obj and obj.admission_code else '',
                widget=forms.TextInput(attrs={'readonly': 'readonly'}),
                required=False
            )
        else:
            exam_type_choices = (
                [('GK', '普通高考')] if province_value == 'JS'
                else [('GK', '普通高考'), ('VE', '高职分类考试')]
            )
            form.base_fields['exam_type'] = forms.ChoiceField(
                label='考试类型',
                choices=exam_type_choices,
                required=True,
                widget=forms.Select()
            )
            form.base_fields['exam_type'].initial = exam_type_value

        # 考生类别（需求 [4](3)：与考试类型联动的下拉，不再依赖已选院校）
        if is_readonly:
            display_name = obj.candidate_type if obj else ''
            if obj:
                try:
                    display_name = dict(obj.get_candidate_type_choices()).get(obj.candidate_type, obj.candidate_type)
                except Exception:
                    display_name = obj.candidate_type
            form.base_fields['candidate_type_display'] = forms.CharField(
                label='考生类别',
                initial=display_name,
                widget=forms.TextInput(attrs={'readonly': 'readonly'}),
                required=False
            )
            if 'candidate_type' in form.base_fields:
                del form.base_fields['candidate_type']
        else:
            stub = SimpleNamespace(
                exam_type=exam_type_value,
                admission_year=int(year_value) if str(year_value).isdigit() else datetime.now().year,
            )
            choices = list(AdmissionMajorCode().get_candidate_type_choices(stub))
            form.base_fields['candidate_type'] = forms.ChoiceField(
                label='考生类别',
                choices=choices,
                required=True,
                widget=forms.Select(),
                initial=obj.candidate_type if obj else '',
            )

        # 招生批次（落库字段：单选下拉；专科批/专科提前批/本科批按省份与考试类型收窄）
        if 'batch' in form.base_fields and not is_readonly:
            batch_choices = [('ZK', '专科批')] if exam_type_value == 'VE' else [
                (code, label) for code, label in BATCH_CHOICES
                if not (province_value == 'JS' and code == 'ZT')
            ]
            form.base_fields['batch'] = forms.ChoiceField(
                label='招生批次',
                choices=batch_choices,
                required=True,
                widget=forms.Select(),
                initial=batch_value,
            )

        # 招生院校（项目）：下拉，由页面脚本按 省/年/考试类型/批次 重填
        if 'admission_code' in form.base_fields:
            form.base_fields['admission_code'].widget = forms.Select()
            form.base_fields['admission_code'].required = True

        # 所属专业组：仅本科批需要且必填，其余批次隐藏
        if 'major_group' in form.base_fields:
            form.base_fields['major_group'].widget = forms.Select()
            form.base_fields['major_group'].required = (batch_value == 'BK')
            if obj and obj.admission_code_id:
                form.base_fields['major_group'].queryset = (
                    AdmissionMajorGroup.objects.filter(admission_code_id=obj.admission_code_id)
                    .order_by('candidate_type', 'group_code')
                )

        return form

    def get_fieldsets(self, request, obj=None):
        if obj and not self.has_change_permission(request, obj):
            # 只读模式：使用显示字段
            return [
                (None, {
                    'fields': (
                        'province',
                        'admission_year',
                        'exam_type',
                        'candidate_type_display',
                        'batch',
                        'admission_code',
                        'major_group',
                        'major_code',
                        'major',
                        'major_direction',
                        'target_region'
                    )
                }),
            ]
        else:
            # 编辑模式：使用原始字段
            return [
                (None, {
                    'fields': (
                        'province',
                        'admission_year',
                        'exam_type',
                        'candidate_type',
                        'batch',
                        'admission_code',
                        'major_group',
                        'major_code',
                        'major',
                        'major_direction',
                        'target_region'
                    )
                }),
            ]

    # 在没有change权限时，将相关字段设为只读
    def get_readonly_fields(self, request, obj=None):
        readonly_fields = list(super().get_readonly_fields(request, obj))
        # 如果没有change权限，将虚拟字段设为只读
        if obj and not self.has_change_permission(request, obj):
            readonly_fields.extend(['province', 'admission_year', 'exam_type', 'candidate_type'])
        return readonly_fields

    class Media:
        # 引入自定义 JS 文件
        js = [
            static('admin/js/update_admission_codes.js'),
            static('admin/js/jiangsu_rules.js'),
        ]