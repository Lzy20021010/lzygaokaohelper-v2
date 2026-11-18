from django.utils import timezone
from common.utils.CacheManager import CacheManager
from django.db import models
from django.core.validators import MinValueValidator
from workflow.models import Student

class ServiceOrder(models.Model):
    # 考生绑定
    student = models.ForeignKey(
        Student,
        on_delete=models.CASCADE,
        related_name='orders'
    )

    # 服务产品（产品管理立项 2026-11-16）：新建订单必须选产品（序列化器强制，见 §十④）；
    # 字段可空**仅为兼容存量 4 单**——Lzy 裁定「不做产品选填，存量 4 单同步清空」，
    # 即存量保持 NULL、不回填。🔴 禁止改成 null=False（存量 4 单会让 migrate 直接失败）。
    # PROTECT 保证「有订单的产品不可物理删除」，删除入口在 ProductDetailView 里转成 400
    product = models.ForeignKey(
        'ServiceProduct',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='orders',
        verbose_name="服务产品"
    )

    # 订单总额
    total_amount = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        validators=[MinValueValidator(0)],
        verbose_name="订单总额"
    )

    # 已付金额
    paid_amount = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        default=0,
        verbose_name="已付金额"
    )

    # 支付状态
    payment_status = models.CharField(
        max_length=2,
        choices=[
            ('UP', '未支付'),
            ('PL', '部分支付'),
            ('PD', '已付清'),
            ('RF', '已退款'),
        ],
        default='UP',
        editable=False,
        verbose_name="支付状态"
    )

    # 订单备注
    notes = models.TextField(
        blank=True,
        null=True,
        verbose_name="备注"
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self._clear_cache()

    def delete(self, *args, **kwargs):
        self._clear_cache()
        super().delete(*args, **kwargs)

    # 清除与订单相关的缓存
    def _clear_cache(self):

        # 清除单个订单缓存
        if hasattr(self, 'id') and self.id:
            cache_key = CacheManager.get_key('workflow', 'order', self.id)
            CacheManager.delete(cache_key)
        
        # 清除学生订单列表缓存
        if hasattr(self, 'student_id') and self.student_id:
            CacheManager.delete_pattern(f'wf:order:list:student-{self.student_id}:*')

    # 从缓存获取订单详情
    @classmethod
    def get_cached(cls, order_id: int):
        cache_key = CacheManager.get_key('workflow', 'order', order_id)
        data = CacheManager.get(cache_key)
        if data:
            return data

        try:
            order = cls.objects.select_related('student__consultant', 'product').get(pk=order_id)
            data = {
                'id': order.id,
                'student_id': order.student_id,
                'student_name': order.student.name if order.student else None,
                'consultant_name': order.student.consultant.username if order.student and order.student.consultant else None,
                'product': order.product_id,
                'product_name': order.product.name if order.product_id else None,
                'product_allow_repeat': order.product.allow_repeat if order.product_id else None,
                'total_amount': str(order.total_amount),
                'paid_amount': str(order.paid_amount),
                'payment_status': order.payment_status,
                'payment_status_display': order.get_payment_status_display(),
                'notes': order.notes,
                'created_at': str(timezone.localtime(order.created_at)) if order.created_at else None,
                'updated_at': str(timezone.localtime(order.updated_at)) if order.updated_at else None,
                'payments': [
                    {
                        'id': p.id,
                        'amount': str(p.amount),
                        'payment_method': p.payment_method,
                        'payment_method_display': p.get_payment_method_display(),
                        'transaction_id': p.transaction_id,
                        'pay_time': str(timezone.localtime(p.pay_time)) if p.pay_time else None,
                        'notes': p.notes,
                        'refund_of': p.refund_of_id,
                        'refund_count': p.refund_count,
                    }
                    for p in order.payments.annotate(
                        refund_count=models.Count('refunds')
                    ).all()
                ]
            }

            # 使用模块默认超时时间
            timeout = CacheManager.get_module_timeout('workflow')
            CacheManager.set(cache_key, data, timeout=timeout)
            return data
        except cls.DoesNotExist:
            return None

    # 通过学生 ID 从缓存获取订单列表
    @classmethod
    def get_list_by_student_cached(cls, student_id: int, user=None):
        # 生成缓存键（包含用户 ID 以区分权限）
        user_id = user.id if user else 'anonymous'
        
        # 添加角色标识到缓存键
        role = getattr(user, 'role', None) if user else 'anonymous'
        cache_key = CacheManager.get_key('workflow', 'order', f'list:student-{student_id}:user-{user_id}:role-{role}')
        
        # 尝试从缓存获取
        data = CacheManager.get(cache_key)
        if data:
            return data
        
        # 从数据库查询
        orders = cls.objects.filter(student_id=student_id).select_related('student__consultant', 'product')
        
        # 根据用户角色进行权限过滤
        if user:
            # 超级管理员和管理员可以看到所有订单
            if user.is_superuser or getattr(user, 'role', None) in ['SA', 'IA']:
                pass  # 不需要过滤
            # 咨询师只能看到自己负责学生的订单
            elif getattr(user, 'role', None) == 'CS':
                orders = orders.filter(student__consultant=user)
            # 其他角色无权访问
            else:
                return []
        else:
            return []
        
        data = [
            {
                'id': order.id,
                'student_id': order.student_id,
                'student_name': order.student.name if order.student else None,
                'consultant_name': order.student.consultant.username if order.student and order.student.consultant else None,
                'product': order.product_id,
                'product_name': order.product.name if order.product_id else None,
                'product_allow_repeat': order.product.allow_repeat if order.product_id else None,
                'total_amount': str(order.total_amount),
                'paid_amount': str(order.paid_amount),
                'payment_status': order.payment_status,
                'payment_status_display': order.get_payment_status_display(),
                'notes': order.notes,
                'created_at': str(timezone.localtime(order.created_at)) if order.created_at else None,
            }
            for order in orders
        ]
        
        # 写入缓存
        timeout = CacheManager.get_module_timeout('workflow')
        CacheManager.set(cache_key, data, timeout=timeout)
        
        return data

    # 清除指定学生的订单列表缓存
    @classmethod
    def clear_list_cache(cls, student_id: int):
        CacheManager.delete_pattern(f'wf:order:list:student-{student_id}:*')

    # 根据实际支付总额更新状态
    def update_payment_status(self):
        # 重新计算总支付金额（只统计支付记录）
        total_paid = self.payments.aggregate(total=models.Sum('amount'))['total'] or 0
        
        # 将 Decimal 转换为 float 以便比较
        total_paid_float = float(total_paid)
        
        # 直接使用支付记录的总和作为已付金额
        self.paid_amount = total_paid
        
        if total_paid_float == 0:
            self.payment_status = 'UP'
        elif total_paid_float < float(self.total_amount):
            self.payment_status = 'PL'
        elif total_paid_float >= float(self.total_amount):
            self.payment_status = 'PD'
        
        self.save(update_fields=['paid_amount', 'payment_status'])

class Payment(models.Model):
    # 咨询订单绑定
    order = models.ForeignKey(
        ServiceOrder,
        on_delete=models.CASCADE,
        related_name='payments'
    )

    # 支付金额
    amount = models.DecimalField(
        max_digits=8,
        decimal_places=2,
        verbose_name="支付金额"
    )

    # 支付方式
    payment_method = models.CharField(
        max_length=2,
        choices=[
            ('WC', '微信'),
            ('AL', '支付宝'),
            ('BK', '银行转账')
        ],
        verbose_name="支付方式"
    )

    # 第三方支付平台订单号
    transaction_id = models.CharField(
        max_length=32,
        blank=True,
        null=True,
        verbose_name="交易流水号"
    )

    # 支付时间
    pay_time = models.DateTimeField(
        # auto_now_add=True,
        blank=True,
        null=True,
        verbose_name="支付时间"
    )

    # 备注
    notes = models.TextField(
        blank=True,
        null=True,
        verbose_name="备注"
    )

    # 退款关联：退款记录指向它冲抵的那笔收款；收款行此字段为 NULL
    refund_of = models.ForeignKey(
        'self',
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='refunds',
        verbose_name="对应原支付记录"
    )

    def save(self, *args, **kwargs):
        super().save(*args, **kwargs)
        self._clear_cache()
        # 更新关联订单的支付状态
        self.order.update_payment_status()

    def delete(self, *args, **kwargs):
        # 保存订单 ID，因为删除后 self.order 将不可用
        order_id = self.order_id
        self._clear_cache()
        super().delete(*args, **kwargs)
        # 从数据库重新获取订单并更新支付状态
        if order_id:
            try:
                order = ServiceOrder.objects.get(pk=order_id)
                order.update_payment_status()
            except ServiceOrder.DoesNotExist:
                pass  # 订单可能已被删除

    # 清除与支付记录相关的缓存
    def _clear_cache(self):
        # 清除单个支付记录缓存
        if hasattr(self, 'id') and self.id:
            cache_key = CacheManager.get_key('workflow', 'payment', self.id)
            CacheManager.delete(cache_key)

            # 原笔被删时，名下退款子记录的单条缓存一并清（级联删除不走子对象 delete()）
            for refund_id in self.refunds.values_list('id', flat=True):
                CacheManager.delete(CacheManager.get_key('workflow', 'payment', refund_id))
        
        # 清除订单的支付列表缓存
        if hasattr(self, 'order_id') and self.order_id:
            CacheManager.delete_pattern(f'wf:payment:list:order-{self.order_id}:*')
        
        # 清除关联订单的缓存
        if hasattr(self, 'order_id') and self.order_id:
            cache_key = CacheManager.get_key('workflow', 'order', self.order_id)
            CacheManager.delete(cache_key)

    # 从缓存获取支付记录详情
    @classmethod
    def get_cached(cls, payment_id: int):
        cache_key = CacheManager.get_key('workflow', 'payment', payment_id)

        data = CacheManager.get(cache_key)
        if data:
            return data

        try:
            payment = cls.objects.select_related('order').get(pk=payment_id)
            data = {
                'id': payment.id,
                'order_id': payment.order_id,
                'amount': str(payment.amount),
                'payment_method': payment.payment_method,
                'payment_method_display': payment.get_payment_method_display(),
                'transaction_id': payment.transaction_id,
                'pay_time': str(timezone.localtime(payment.pay_time)) if payment.pay_time else None,
                'notes': payment.notes,
                'refund_of': payment.refund_of_id,
                'refund_count': payment.refunds.count(),
            }

            # 使用模块默认超时时间
            timeout = CacheManager.get_module_timeout('workflow')
            CacheManager.set(cache_key, data, timeout=timeout)
            return data
        except cls.DoesNotExist:
            return None

    # 通过订单 ID 从缓存获取支付记录列表
    @classmethod
    def get_list_by_order_cached(cls, order_id: int, user=None):
        # 生成缓存键（包含用户 ID 以区分权限）
        user_id = user.id if user else 'anonymous'
        role = getattr(user, 'role', None) if user else 'anonymous'
        cache_key = CacheManager.get_key('workflow', 'payment', f'list:order-{order_id}:user-{user_id}:role-{role}')
        
        # 尝试从缓存获取
        data = CacheManager.get(cache_key)
        if data:
            return data
        
        # 从数据库查询
        payments = cls.objects.filter(order_id=order_id)
        
        # 根据用户角色进行权限过滤
        if user:
            # 超级管理员和管理员可以看到所有支付记录
            if user.is_superuser or getattr(user, 'role', None) in ['SA', 'IA']:
                pass  # 不需要过滤
            # 咨询师只能看到自己负责学生相关的支付记录
            elif getattr(user, 'role', None) == 'CS':
                payments = payments.filter(order__student__consultant=user)
            # 其他角色无权访问
            else:
                data = []
                return data
        else:
            data = []
            return data
        
        # T75：一次性 annotate 退款笔数，避免逐条 count 造成 N+1（必须放在全部 filter() 之后）
        payments = payments.annotate(refund_count=models.Count('refunds'))

        data = [
            {
                'id': p.id,
                'order_id': p.order_id,
                'amount': str(p.amount),
                'payment_method': p.payment_method,
                'payment_method_display': p.get_payment_method_display(),
                'transaction_id': p.transaction_id,
                'pay_time': str(timezone.localtime(p.pay_time)) if p.pay_time else None,
                'notes': p.notes,
                'refund_of': p.refund_of_id,
                'refund_count': p.refund_count,
            }
            for p in payments
        ]
        
        # 写入缓存
        timeout = CacheManager.get_module_timeout('workflow')
        CacheManager.set(cache_key, data, timeout=timeout)
        
        return data

    # 清除指定订单的支付列表缓存
    @classmethod
    def clear_list_cache(cls, order_id: int):
        CacheManager.delete_pattern(f'wf:payment:list:order-{order_id}:*')