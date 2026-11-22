from django import forms
from django.templatetags.static import static
from core_data.admin import BaseImportAdmin
from core_data.resources import AdmissionCodeResource
from core_data.filters import *
from core_data.models import AdmissionCode
from core_data.models.AdmissionCodeModel import split_batches

class AdmissionCodeAdminForm(forms.ModelForm):
    batch = forms.MultipleChoiceField(
        label="招生批次",
        choices=AdmissionCode.BATCH_CHOICES,
        required=True,
        widget=forms.CheckboxSelectMultiple,
    )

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

        # 省份/考试类型→批次联动：江苏不设专科提前批；高职分类考试只有专科批
        province_code = (
            self.data.get('province')
            or self.initial.get('province')
            or getattr(self.instance, 'province', None)
        )
        exam_type_code = (
            self.data.get('exam_type')
            or self.initial.get('exam_type')
            or getattr(self.instance, 'exam_type', None)
        )
        if 'batch' in self.fields:
            if exam_type_code == 'VE':
                choices = [('ZK', '专科批')]
            else:
                choices = [
                    (code, label) for code, label in AdmissionCode.BATCH_CHOICES
                    if not (province_code == 'JS' and code == 'ZT')
                ]
            self.fields['batch'].choices = choices
            if self.instance and self.instance.pk:
                self.fields['batch'].initial = split_batches(self.instance.batch)
            elif exam_type_code == 'VE':
                self.fields['batch'].initial = ['ZK']

    def clean_batch(self):
        codes = split_batches(self.cleaned_data.get('batch'))
        if not codes:
            raise forms.ValidationError('招生批次不能为空')
        province = (self.cleaned_data.get('province') or '').strip()
        if province == 'JS' and 'ZT' in codes:
            raise forms.ValidationError('江苏省不设置专科提前批')
        return ','.join(codes)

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
    list_display = ['province','admission_year','exam_type','batch_display','project_code','project_name']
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
    def batch_display(self, obj):
        return obj.batch_text or '-'
    batch_display.short_description = "招生批次"

    def get_queryset(self, request):
        """弹窗候选收窄：URL 带 batch__contains=BK 时只给含本科批的项目。

        参数由 AdmissionMajorGroup.admission_code 的 limit_choices_to 生成，
        仅专业组表单的 raw_id 弹窗会带上；本页自身筛选器不受影响。
        """
        qs = super().get_queryset(request)
        if (request.GET.get('batch__contains') or '').strip().upper() == 'BK':
            qs = qs.filter(batch__regex=r'(^|,)BK(,|$)')
        return qs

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
            static('admin/js/university_filter.js'),
            static('admin/js/jiangsu_rules.js'),
        ]