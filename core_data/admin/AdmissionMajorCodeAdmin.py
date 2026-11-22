from django import forms
from django.templatetags.static import static
from core_data.admin import BaseImportAdmin
from core_data.resources import AdmissionMajorCodeResource
from core_data.filters import *
from datetime import datetime
from common.province import PROVINCE_CHOICES

class AdmissionMajorCodeAdmin(BaseImportAdmin):
    list_display = [
        'province_display',
        'admission_year_display',
        'exam_type_display',
        'candidate_type_display',
        'project_code_display',
        'project_name_display',
        'major_code',
        'major_group',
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
            'project_code_display',
            'project_name_display',
            'major_code',
            'major_group',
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
        
        # 检查是否为只读模式
        is_readonly = obj and not self.has_change_permission(request, obj)
        
        # 招生省份（不落库虚拟字段，联动最上游）
        province_value = (
            (request.POST.get('province') if request.method == 'POST' else None)
            or (obj.admission_code.province if obj and obj.admission_code else None)
            or 'FJ'
        )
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

        # 添加虚拟字段并设置初始值
        form.base_fields['admission_year'] = forms.Field(
            label='招生年份',
            required=False,
            widget=forms.NumberInput(attrs={
                'min': 2022,
                'max': datetime.now().year,
                'value': obj.admission_code.admission_year if obj and obj.admission_code else datetime.now().year
            })
        )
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
                required=False,
                widget=forms.Select()
            )
            if obj and obj.admission_code:
                form.base_fields['exam_type'].initial = obj.admission_code.exam_type

        # 考生类别字段处理
        if obj:
            try:
                # 获取显示名称
                choices = obj.get_candidate_type_choices()
                choice_dict = dict(choices)
                display_name = choice_dict.get(obj.candidate_type, obj.candidate_type)
            except Exception as e:
                display_name = obj.candidate_type
            if is_readonly:
                # 只读模式：创建新的显示字段
                form.base_fields['candidate_type_display'] = forms.CharField(
                    label='考生类别',
                    initial=display_name,
                    widget=forms.TextInput(attrs={'readonly': 'readonly'}),
                    required=False
                )
                # 从表单中移除原始字段
                if 'candidate_type' in form.base_fields:
                    del form.base_fields['candidate_type']
            else:
                # 编辑模式：保持原有逻辑
                if 'candidate_type' in form.base_fields:
                    form.base_fields['candidate_type'].widget = forms.Select()
                    form.base_fields['candidate_type'].widget.choices = choices
                    form.base_fields['candidate_type'].initial = obj.candidate_type
        
        # 招生代码字段
        if 'admission_code' in form.base_fields:
            form.base_fields['admission_code'].widget = forms.Select()

        return form

    # 根据权限动态调整字段集
    def get_fieldsets(self, request, obj=None):
        if obj and not self.has_change_permission(request, obj):
            # 只读模式：使用显示字段
            return [
                (None, {
                    'fields': (
                        'province',
                        'admission_year',
                        'exam_type',
                        'admission_code',
                        'candidate_type_display',  # 使用显示字段
                        'major_code',
                        'major_group',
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
                        'admission_code',
                        'candidate_type',
                        'major_code',
                        'major_group',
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
        ]