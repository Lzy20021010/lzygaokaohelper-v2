from common.utils.CacheManager import CacheManager
from django.db import models
import logging

logger = logging.getLogger(__name__)


class AdmissionMajorGroup(models.Model):
    """专业组（BE-W21-52：由 AdmissionMajorCode 三字段拆出单设模型）。"""

    # 招生院校代码
    admission_code = models.ForeignKey(
        'AdmissionCode',
        on_delete=models.CASCADE,
        related_name='major_groups',
        verbose_name="招生院校（项目）代码和名称"
    )

    # 专业组代号
    group_code = models.CharField(max_length=10, verbose_name="专业组代号")

    # 再选科目
    subject_requirement = models.CharField(
        max_length=100, blank=True, default='', verbose_name="再选科目"
    )

    # 专业组备注
    group_remark = models.CharField(
        max_length=100, blank=True, default='', verbose_name="专业组备注"
    )

    def __str__(self):
        return f"{self.admission_code} - {self.group_code}"

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self._clear_cache()

    def delete(self, *args, **kwargs):
        self._clear_cache()
        super().delete(*args, **kwargs)

    def _clear_cache(self):
        logger.debug("清除专业组变更后的专业代码与招生代码过滤缓存")
        CacheManager.delete_pattern('cd:admissionmajorcode:*')
        CacheManager.delete_pattern('cd:admission_code:filter:*')

    class Meta:
        verbose_name = "专业组"
        verbose_name_plural = "专业组库"
        ordering = ['admission_code', 'group_code']
        permissions = [
            ("import_admissionmajorgroup", "Can import admission major groups")
        ]
        constraints = [
            models.UniqueConstraint(
                fields=['admission_code', 'group_code'],
                name='unique_admission_major_group'
            )
        ]
