from django.core.validators import RegexValidator
from django.db import models

class MajorCatalog(models.Model):
    # 专业代码
    major_code = models.CharField(
        max_length=7,
        validators=[
            RegexValidator(
                r'^\d{6}([TK]?)$',
                message="专业代码必须为6位数字，可选附加字母T或K"
            )
        ],
        verbose_name="专业代码"
    )

    # 专业名称
    major_name = models.CharField(max_length=100, verbose_name="专业名称")

    # 专业大类名称
    major_category = models.CharField(max_length=100, verbose_name="专业大类名称")

    # 专业小类名称
    sub_category = models.CharField(max_length=100, verbose_name="专业小类名称")

    def __str__(self):
        return f"({self.major_code}){self.major_name}"

    class Meta:
        verbose_name = "专业数据"
        verbose_name_plural = "高职（专科）专业目录"
        ordering = ['major_code']
        # 添加自定义权限
        permissions = [
            ("import_majorcatalog", "Can import major catalogs")
        ]