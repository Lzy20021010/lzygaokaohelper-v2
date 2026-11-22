from django.core.validators import RegexValidator
from django.db import models

class MajorCatalog(models.Model):
    EDUCATION_LEVEL_CHOICES = [('OG', '普通本科'), ('VG', '职业本科'), ('JC', '专科')]
    # 学历层次
    education_level = models.CharField(max_length=2, choices=EDUCATION_LEVEL_CHOICES,
                                      blank=False, default='', verbose_name="学历层次")

    # 专业大类名称
    major_category = models.CharField(max_length=100, verbose_name="学科门类（专业大类）")

    # 专业小类名称
    sub_category = models.CharField(max_length=100, verbose_name="专业小类名称")

    # 专业代码
    major_code = models.CharField(
        max_length=8,
        validators=[
            RegexValidator(
                r'^\d{6}[A-Z]{0,2}$',
                message="专业代码必须为6位数字，可选附加1~2位大写字母后缀"
            )
        ],
        verbose_name="专业代码"
    )

    # 专业名称
    major_name = models.CharField(max_length=100, verbose_name="专业名称")

    def __str__(self):
        return f"({self.major_code}){self.major_name}"

    class Meta:
        verbose_name = "专业数据"
        verbose_name_plural = "专业目录"
        ordering = ['major_code']
        constraints = [
            models.UniqueConstraint(fields=['major_code', 'education_level'],
                                    name='unique_major_catalog_code_level')
        ]
        # 添加自定义权限
        permissions = [
            ("import_majorcatalog", "Can import major catalogs")
        ]
