from django.utils import timezone
from django.db.models import Sum
from rest_framework import serializers
from ..models import ServiceOrder, Payment


class PaymentSerializer(serializers.ModelSerializer):
    payment_method_display = serializers.CharField(source='get_payment_method_display', read_only=True)
    order_id = serializers.IntegerField(source='order.id', read_only=True)
    refund_count = serializers.IntegerField(source='refunds.count', read_only=True)

    class Meta:
        model = Payment
        fields = '__all__'
        read_only_fields = [
            'id', 'pay_time', 'payment_method_display', 'order_id',
            'refund_of', 'refund_count',
        ]

    def validate(self, attrs):
        instance = self.instance

        # 收款行：金额必须为正；且不得因本次修改使已付金额增加并超过订单总额
        # 与新增收款同口径（见 PaymentCreateSerializer.validate）
        if instance is None or instance.refund_of_id is None:
            if instance is not None:
                new_amount = attrs.get('amount', instance.amount)
                if new_amount is not None and new_amount <= 0:
                    raise serializers.ValidationError({'amount': '收款金额必须大于0'})
                if new_amount is not None and new_amount != instance.amount:
                    order = instance.order
                    total_paid = order.payments.aggregate(total=Sum('amount'))['total'] or 0
                    new_total = total_paid - instance.amount + new_amount
                    # 历史超付态（总额被改小造成）只允许往下调，不锁死
                    if new_total > order.total_amount and new_total >= total_paid:
                        raise serializers.ValidationError({
                            'amount': (
                                f'本次修改后已付金额将变为 ¥{new_total:.2f}，'
                                f'超过订单总额 ¥{order.total_amount:.2f}，请核对收款金额。'
                            )
                        })
            return attrs
        # 退款行：金额必须仍为负，且不得超出所属原笔的可退余额
        amount = attrs.get('amount', instance.amount)
        if amount is None or amount >= 0:
            raise serializers.ValidationError({'amount': '退款金额必须为负数。'})

        parent = instance.refund_of
        refunded = parent.refunds.exclude(pk=instance.pk).aggregate(
            total=Sum('amount')
        )['total'] or 0
        available = parent.amount + refunded
        if abs(amount) > available:
            raise serializers.ValidationError({
                'amount': f'该笔支付最多还能退 ¥{available:.2f}。'
            })

        attrs['payment_method'] = parent.payment_method
        return attrs

    def create(self, validated_data):
        payment = Payment.objects.create(**validated_data)
        # 自动设置支付时间
        if not payment.pay_time:
            payment.pay_time = timezone.now()
            payment.save()
        return payment

class PaymentCreateSerializer(serializers.ModelSerializer):
    # 明确包含order字段，但设为只读且非必需
    order = serializers.PrimaryKeyRelatedField(
        queryset=ServiceOrder.objects.all(),
        required=False,
        write_only=True
    )
    # 退款时必填：指向本次退的是哪一笔收款
    refund_of = serializers.PrimaryKeyRelatedField(
        queryset=Payment.objects.all(),
        required=False,
        allow_null=True,
        write_only=True
    )

    class Meta:
        model = Payment
        fields = ['order', 'amount', 'payment_method', 'transaction_id', 'notes', 'refund_of']
        extra_kwargs = {
            'amount': {'required': True},
            # 退款模式下支付方式由后端沿用原笔，故此处不再强制必填，由 validate 兜底
            'payment_method': {'required': False},
            'order': {'required': False}  # order字段不是必需的，会在视图层设置
        }

    def validate(self, attrs):
        order = attrs.get('order')
        amount = attrs.get('amount')
        refund_of = attrs.get('refund_of')

        # ---------- 收款 ----------
        if refund_of is None:
            if amount is None or amount <= 0:
                raise serializers.ValidationError({'amount': '支付金额必须大于0'})
            if not attrs.get('payment_method'):
                raise serializers.ValidationError({'payment_method': '请选择支付方式。'})
            # 收款后不得超付；退款不受此限
            if order is not None:
                total_paid = order.payments.aggregate(total=Sum('amount'))['total'] or 0
                if total_paid + amount > order.total_amount:
                    raise serializers.ValidationError({
                        'amount': (
                            f'本次收款后已付金额将变为 ¥{total_paid + amount:.2f}，'
                            f'超过订单总额 ¥{order.total_amount:.2f}，请核对收款金额。'
                        )
                    })
            return attrs

        # ---------- 退款 ----------
        if amount is None or amount >= 0:
            raise serializers.ValidationError({'amount': '退款金额必须为负数。'})
        if refund_of.refund_of_id is not None:
            raise serializers.ValidationError({'refund_of': '该记录本身就是退款，不能对它再发起退款。'})
        if order is not None and refund_of.order_id != order.id:
            raise serializers.ValidationError({'refund_of': '只能对本订单的支付记录发起退款。'})

        refunded = refund_of.refunds.aggregate(total=Sum('amount'))['total'] or 0
        available = refund_of.amount + refunded      # 已退为负，此处即「还能退多少」
        if abs(amount) > available:
            raise serializers.ValidationError({
                'amount': f'该笔支付最多还能退 ¥{available:.2f}。'
            })

        # 口径⑤：支付方式一律沿用原笔，前端传什么都不采信
        attrs['payment_method'] = refund_of.payment_method
        return attrs

    def create(self, validated_data):
        # 确保order字段存在
        if 'order' not in validated_data:
            raise serializers.ValidationError({'order': '订单信息不能为空'})

        payment = Payment.objects.create(**validated_data)
        # 自动设置支付时间
        if not payment.pay_time:
            payment.pay_time = timezone.now()
            payment.save()
        return payment

class ServiceOrderSerializer(serializers.ModelSerializer):
    payments = PaymentSerializer(many=True, read_only=True)
    payment_status_display = serializers.CharField(source='get_payment_status_display', read_only=True)
    student_name = serializers.CharField(source='student.name', read_only=True)
    consultant_name = serializers.CharField(source='student.consultant.username', read_only=True)
    student_id = serializers.IntegerField(source='student.id', read_only=True)
    # 存量订单 product 为 NULL 时，source='product.name' 会让 DRF 抛 SkipField 直接丢掉整个键；
    # 改用方法字段显式返回 None，保证 product／product_name／product_allow_repeat 三键恒在。
    product_name = serializers.SerializerMethodField()
    product_allow_repeat = serializers.SerializerMethodField()
    
    class Meta:
        model = ServiceOrder
        fields = '__all__'
        read_only_fields = ['id', 'payment_status', 'created_at', 'updated_at',
                           'payment_status_display', 
                           'payments', 'student_name', 'consultant_name', 'student_id',
                           'paid_amount']  # WF-CONTRACT-20261007-src(W-1): 只读派生字段，唯一真相来源=payments 汇总
    
    def get_product_name(self, obj):
        return obj.product.name if obj.product_id else None

    def get_product_allow_repeat(self, obj):
        return obj.product.allow_repeat if obj.product_id else None

    def validate_total_amount(self, value):
        if value <= 0:
            raise serializers.ValidationError("订单总额必须大于0")
        return value
    
    def validate(self, attrs):
        # WF-CONTRACT-20261007-src(W-1): 契约显式条款——宁可报错，不静默丢弃
        if 'paid_amount' in self.initial_data:
            raise serializers.ValidationError({
                'paid_amount': '已付金额由支付记录自动汇总，不能直接修改。如需更正，请新增、修改或删除对应的支付记录。'
            })

        # 产品管理立项（2026-11-16）§三：一单一产品。Lzy 2026-11-17 22:44 裁定——
        # 历史订单全部按新口径执行（当前订单均为测试数据，不做兼容）：任何一次修改
        # 都必须挂产品，产品的省份／类型／年度／接单窗口一律按新建标准核验。
        product = attrs.get('product')
        if product is None and self.instance is not None:
            product = self.instance.product
        if product is None:
            raise serializers.ValidationError({'product': '请选择服务产品。'})

        student = attrs.get('student')
        if student is None and self.instance is not None:
            student = self.instance.student

        # 产品 × 考生 一致性，拦截落点在后端
        if student is not None:
            # 产品已无「基础定价」兜底：不覆盖考生省份／类型时定价解析为 None，
            # 会带出 0 元订单，因此两条一致性校验必须在后端拦下。
            if (
                product.provinces
                and student.exam_province
                and student.exam_province not in product.provinces
            ):
                raise serializers.ValidationError({
                    'product': f'产品「{product.name}」不面向考生所在省份提供服务。'
                })
            if product.exam_types and student.exam_type not in product.exam_types:
                product_names = '、'.join(product.exam_type_names())
                raise serializers.ValidationError({
                    'product': (
                        f'产品「{product.name}」适用于{product_names}，'
                        f'与考生「{student.get_exam_type_display()}」不匹配。'
                    )
                })
            if (
                product.valid_year
                and student.admission_year
                and student.admission_year != product.valid_year
            ):
                raise serializers.ValidationError({
                    'product': (
                        f'产品「{product.name}」适用于 {product.valid_year} 年招生，'
                        f'该考生为 {student.admission_year} 年招生，不能开单。'
                    )
                })
            if product.order_start_date and product.order_end_date and student.order_date:
                if not (
                    product.order_start_date
                    <= student.order_date
                    <= product.order_end_date
                ):
                    raise serializers.ValidationError({
                        'product': (
                            f'产品「{product.name}」的有效接单时间为 '
                            f'{product.order_start_date:%Y-%m-%d} 至 '
                            f'{product.order_end_date:%Y-%m-%d}，'
                            f'该考生接单时间 {student.order_date:%Y-%m-%d} 不在该区间内。'
                        )
                    })
            if not product.allow_repeat:
                dup = ServiceOrder.objects.filter(student=student, product=product) \
                    .exclude(payment_status='RF')
                if self.instance is not None:
                    dup = dup.exclude(pk=self.instance.pk)
                if dup.exists():
                    raise serializers.ValidationError({
                        'product': (
                            f'该考生已开通过产品「{product.name}」，'
                            f'该产品不支持重复开单。如需追加，请选择支持多次开单的产品。'
                        )
                    })

        return attrs

    def create(self, validated_data):
        # 创建订单时自动设置支付状态
        order = ServiceOrder.objects.create(**validated_data)
        order.update_payment_status()
        return order
    
    def update(self, instance, validated_data):
        # 更新订单信息
        for attr, value in validated_data.items():
            setattr(instance, attr, value)
        instance.save()
        # WF-CONTRACT-20261007-src(W-1): paid_amount 已收为只读派生，状态重算入口收敛到
        # Payment 模型钩子与 OrderDetailView 的 total_amount 分支，此处不再接受 validated_data 驱动
        return instance

class OrderStatisticsSerializer(serializers.Serializer):
    total_orders = serializers.IntegerField()
    total_amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    paid_amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    unpaid_amount = serializers.DecimalField(max_digits=10, decimal_places=2)
    payment_status_stats = serializers.DictField()
