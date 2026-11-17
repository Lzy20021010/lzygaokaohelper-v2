from django.utils import timezone
from rest_framework import serializers
from ..models import ServiceOrder, Payment


class PaymentSerializer(serializers.ModelSerializer):
    payment_method_display = serializers.CharField(source='get_payment_method_display', read_only=True)
    order_id = serializers.IntegerField(source='order.id', read_only=True)

    class Meta:
        model = Payment
        fields = '__all__'
        read_only_fields = ['id', 'pay_time', 'payment_method_display', 'order_id']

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
    
    class Meta:
        model = Payment
        fields = ['order', 'amount', 'payment_method', 'transaction_id', 'notes']
        extra_kwargs = {
            'amount': {'required': True},
            'payment_method': {'required': True},
            'order': {'required': False}  # order字段不是必需的，会在视图层设置
        }

    def validate_amount(self, value):
        if value <= 0:
            raise serializers.ValidationError("支付金额必须大于0")
        return value
    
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

        # 产品管理立项（2026-11-16）§三：一单一产品。Lzy 裁定「不做产品选填」——
        # **新建**订单必须选产品；存量 4 单的 product 保持 NULL，编辑它们（PATCH 不带
        # product 字段）不受这条约束，否则补个备注都会被拦。
        if self.instance is None and not attrs.get('product'):
            raise serializers.ValidationError({'product': '请选择服务产品。'})

        student = attrs.get('student')
        if student is None and self.instance is not None:
            student = self.instance.student

        # 产品管理立项（2026-11-16）§三 ②③：产品 × 考生 两条一致性，拦截落点在后端
        if 'product' in attrs or 'student' in attrs:
            product = attrs.get('product')
            if product is None and self.instance is not None:
                product = self.instance.product
            if product is not None and student is not None:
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
                # 产品年度化（Lzy 2026-11-17）：**只在新建时**判，避免历史订单
                # 因产品换年度而失效（PATCH 老订单不能被这条拦住）。
                if self.instance is None:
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
