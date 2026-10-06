from common.utils.CacheManager import CacheManager
from django.db import models
from workflow.models import Student

class ServiceProgress(models.Model):
    # 绑定考生
    student = models.OneToOneField(
        Student,
        on_delete=models.CASCADE,
        related_name='progress'
    )

    # 状态
    status = models.CharField(
        max_length=2,
        choices=(
            ('IN', '待咨询'),
            ('PA', '已付费'),
            ('AN', '分析中'),
            ('DR', '方案初稿'),
            ('FI', '方案终稿'),
            ('CO', '已完成'),
            ('AR', '已归档'),
        ),
        default='IN',
        verbose_name="状态"
    )

    # 最后联系时间
    last_contact = models.DateTimeField(
        blank=True,
        null=True,
        verbose_name="最后联系时间"
    )

    # 下一步计划
    next_step = models.TextField(
        blank=True,
        null=True,
        verbose_name="下一步计划"
    )

    # 历史记录
    history = models.JSONField(
        blank=True,
        null=True,
        default=list,
        verbose_name="历史记录"
    )  # 存储状态变更日志

    # 最终录取院校专业
    final_admission_major = models.ForeignKey(
        'core_data.AdmissionMajorCode',
        on_delete=models.SET_NULL,
        blank=True,
        null=True,
        verbose_name="最终录取院校专业"
    )

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self._clear_cache()

    def delete(self, *args, **kwargs):
        self._clear_cache()
        super().delete(*args, **kwargs)

    # 清除与服务进度相关的缓存
    def _clear_cache(self):
        # 清除单个进度缓存
        if hasattr(self, 'id') and self.id:
            cache_key = CacheManager.get_key('workflow', 'progress', self.id)
            CacheManager.delete(cache_key)
        
        # 清除学生的进度缓存
        if hasattr(self, 'student_id') and self.student_id:
            cache_key = CacheManager.get_key('workflow', 'progress', f'student:{self.student_id}')
            CacheManager.delete(cache_key)

    # 从缓存获取服务进度详情
    @classmethod
    def get_cached(cls, progress_id: int):
        cache_key = CacheManager.get_key('workflow', 'progress', progress_id)

        data = CacheManager.get(cache_key)
        if data:
            return data

        try:
            progress = cls.objects.select_related('student__consultant').get(pk=progress_id)
            data = {
                'id': progress.id,
                'student_id': progress.student_id,
                'student_name': progress.student.name if progress.student else None,
                'consultant_name': progress.student.consultant.username if progress.student and progress.student.consultant else None,
                'status': progress.status,
                'status_display': progress.get_status_display(),
                'last_contact': str(progress.last_contact) if progress.last_contact else None,
                'next_step': progress.next_step,
                'history': progress.history,
                'final_admission_major_id': progress.final_admission_major_id,
                'final_admission_major_name': str(progress.final_admission_major) if progress.final_admission_major else None,
            }

            # 使用模块默认超时时间
            timeout = CacheManager.get_module_timeout('workflow')
            CacheManager.set(cache_key, data, timeout=timeout)
            return data
        except cls.DoesNotExist:
            return None

    # 通过学生 ID 从缓存获取进度
    @classmethod
    def get_by_student_cached(cls, student_id: int):
        cache_key = CacheManager.get_key('workflow', 'progress', f'student:{student_id}')
        
        # 尝试从缓存获取
        data = CacheManager.get(cache_key)
        if data:
            return data
        
        # 从数据库查询
        try:
            progress = cls.objects.get(student_id=student_id)
            
            data = {
                'id': progress.id,
                'student_id': progress.student_id,
                'student_name': progress.student.name if progress.student else None,
                'consultant_name': progress.student.consultant.username if progress.student and progress.student.consultant else None,
                'status': progress.status,
                'status_display': progress.get_status_display(),
                'last_contact': str(progress.last_contact) if progress.last_contact else None,
                'next_step': progress.next_step,
                'history': progress.history,
                'final_admission_major_id': progress.final_admission_major_id,
                'final_admission_major_name': str(progress.final_admission_major) if progress.final_admission_major else None,
            }
            
            # 写入缓存
            timeout = CacheManager.get_module_timeout('workflow')
            CacheManager.set(cache_key, data, timeout=timeout)
            
            return data
        except cls.DoesNotExist:
            return None

    # 清除指定学生的进度缓存
    @classmethod
    def clear_by_student_cache(cls, student_id: int):
        cache_key = CacheManager.get_key('workflow', 'progress', f'student:{student_id}')
        CacheManager.delete(cache_key)