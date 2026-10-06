from django.db import models
from django.core.exceptions import ValidationError

class AdmissionData(models.Model):
    # 招生院校（项目）和专业
    admission_major = models.ForeignKey(
        'AdmissionMajorCode',
        on_delete=models.CASCADE,
        related_name='admission_plans',
        verbose_name="招生院校（项目）和专业"
    )

    # 计划人数
    planned_enrollment = models.CharField(
        max_length=10,
        verbose_name="计划人数",
    )

    # 最高分
    highest_score = models.CharField(
        max_length=10,
        blank=True,
        null=True,
        verbose_name="最高分"
    )

    # 最低分
    lowest_score = models.CharField(
        max_length=10,
        blank=True,
        null=True,
        verbose_name="最低分"
    )

    # 平均分
    average_score = models.CharField(
        max_length=10,
        blank=True,
        null=True,
        verbose_name="平均分"
    )

    # 投档位次
    admission_rank = models.CharField(
        max_length=10,
        blank=True,
        null=True,
        verbose_name="投档位次"
    )

    # 收费标准
    tuition_fee = models.CharField(
        max_length=50,
        verbose_name="收费标准"
    )

    # 备注
    remarks = models.TextField(
        blank=True,
        null=True,
        verbose_name="备注"
    )

    def clean(self):
        """
        自定义验证逻辑：
        - 最高分、最低分不能超过 750
        - 平均分最多保留两位小数
        """
        if self.highest_score:
            try:
                score = float(self.highest_score)
                if score > 750:
                    raise ValidationError("最高分不能超过 750")
            except ValueError:
                raise ValidationError("最高分必须是有效的数字")

        if self.lowest_score:
            try:
                score = float(self.lowest_score)
                if score > 750:
                    raise ValidationError("最低分不能超过 750")
            except ValueError:
                raise ValidationError("最低分必须是有效的数字")

        if self.average_score:
            try:
                score = float(self.average_score)
                if score > 750:
                    raise ValidationError("平均分不能超过 750")
                if len(str(score).split('.')[-1]) > 2:
                    raise ValidationError("平均分最多保留两位小数")
            except ValueError:
                raise ValidationError("平均分必须是有效的数字")

    def __str__(self):
        return f"{self.admission_major}"

    class Meta:
        verbose_name = "招生数据"
        verbose_name_plural = "招生院校（项目）专业数据库"
        # 添加自定义权限
        permissions = [
            ("import_admissiondata", "Can import admission datas")
        ]