from django import forms
from django.templatetags.static import static
from core_data.admin import BaseImportAdmin
from core_data.resources import AdmissionCodeResource
from core_data.filters import *

class AdmissionCodeAdminForm(forms.ModelForm):
    university_region = forms.ChoiceField(
        label="院校所在地区",
        required=True,  # 设置为必填
        choices=[]  # 动态填充
    )
    university_level = forms.ChoiceField(
        label="院校办学层次",
        required=True,  # 设置为必填
        choices=[]  # 动态填充
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # 动态填充 choices，添加安全检查
        if 'university_region' in self.fields:
            self.fields['university_region'].choices = self.get_region_choices()
        if 'university_level' in self.fields:
            self.fields['university_level'].choices = self.get_level_choices()

        # 省份→考试类型联动：江苏不设置高职分类考试（VE）
        province = (
            self.data.get('province')
            or self.initial.get('province')
            or getattr(self.instance, 'province', None)
        )
        if 'exam_type' in self.fields:
            exam_choices = list(self.fields['exam_type'].choices)
            if province == 'JS':
                narrowed = [c for c in exam_choices if c[0] == 'GK']
            else:
                narrowed = [c for c in exam_choices if c[0] in ('GK', 'VE', '')]
            if narrowed:
                self.fields['exam_type'].choices = narrowed

        # 考试类型→招生批次条件必填：GK 必填、VE 可空（语义由模型 clean() 兜底）
        if 'batch' in self.fields:
            exam_type = (
                self.data.get('exam_type')
                or self.initial.get('exam_type')
                or getattr(self.instance, 'exam_type', None)
                or 'GK'
            )
            self.fields['batch'].required = (exam_type == 'GK')

    def get_region_choices(self):
        # 从数据库获取所有地区并去重排序
        regions = University.objects.values_list('region', flat=True).distinct()
        unique_regions = sorted(list(set(regions)),key=lambda x: x.encode('gbk'))
        return [(region, region) for region in unique_regions if region]

    def get_level_choices(self):
        # 从数据库获取所有办学层次并映射显示名称
        levels = University.objects.values_list('education_level', flat=True).distinct()
        EDUCATION_LEVEL_MAP = {'UG': '本科', 'JC': '专科'}
        unique_levels = sorted(list(set(levels)), reverse=True)
        return [(level, EDUCATION_LEVEL_MAP.get(level, level)) for level in unique_levels if level]

class AdmissionCodeAdmin(BaseImportAdmin):
    list_display = ['province','admission_year','exam_type','batch','project_code','project_name']
    list_filter = [
        ACCodeProvinceFilter,
        ACCodeYearFilter,
        ACCodeExamTypeFilter,
        ACCodeBatchFilter,
        ACUniversitySchoolNatureFilter,
        ACUniversityEducationLevelFilter,
        ACUniversityRegionFilter,
        ACUniversityRegionTypeFilter,
        ACUniversityCityTypeFilter,
    ]
    search_fields = ['admission_year', 'exam_type', 'project_name']
    resource_classes = [AdmissionCodeResource]
    form = AdmissionCodeAdminForm

    # 处理虚拟字段
    def university_region(self, obj):
        """显示院校所在地区"""
        if obj.university:
            return obj.university.region
        return "-"
    university_region.short_description = "院校所在地区"
    def university_level(self, obj):
        """显示院校办学层次"""
        if obj.university:
            EDUCATION_LEVEL_MAP = {'UG': '本科', 'JC': '专科'}
            return EDUCATION_LEVEL_MAP.get(obj.university.education_level, obj.university.education_level)
        return "-"
    university_level.short_description = "院校办学层次"

    def get_ordering(self, request):
        """
        自定义排序规则：
        1. 按招生年份升序
        2. 按考试类型升序
        3. 按项目代码升序
        """
        return [
            'admission_year',
            'exam_type',
            'project_code'
        ]

    def get_fieldsets(self, request, obj=None):
        # 自定义字段顺序，将虚拟字段放在最前面
        fieldsets = [
            (None, {
                'fields': (
                    'province',
                    'admission_year',
                    'exam_type',
                    'batch',
                    'university_region',
                    'university_level',
                    'university',
                    'project_code',
                    'project_name'
                )
            }),
        ]
        return fieldsets

    # 在没有change权限时，将虚拟字段设为只读
    def get_readonly_fields(self, request, obj=None):
        readonly_fields = list(super().get_readonly_fields(request, obj))
        
        # 如果没有change权限或者在查看模式下，将虚拟字段设为只读
        if obj and not self.has_change_permission(request, obj):
            readonly_fields.extend(['university_region', 'university_level'])
        
        return readonly_fields

    # 自定义表单，处理只读模式下的初始值显示
    def get_form(self, request, obj=None, **kwargs):
        form = super().get_form(request, obj, **kwargs)

        # 如果是编辑现有对象且没有change权限，在表单中设置初始值
        if obj and obj.university and not self.has_change_permission(request, obj):
            # 为只读字段设置显示值，添加安全检查
            if 'university_region' in form.base_fields:
                form.base_fields['university_region'].choices = [
                    (obj.university.region, obj.university.region)
                ]
                form.base_fields['university_region'].initial = obj.university.region

            if 'university_level' in form.base_fields:
                # 获取办学层次的显示名称
                EDUCATION_LEVEL_MAP = {'UG': '本科', 'JC': '专科'}
                level_display = EDUCATION_LEVEL_MAP.get(obj.university.education_level, obj.university.education_level)
                
                form.base_fields['university_level'].choices = [
                    (obj.university.education_level, level_display)
                ]
                form.base_fields['university_level'].initial = obj.university.education_level

        return form

    class Media:
        js = [
            static('admin/js/university_filter.js')
        ]