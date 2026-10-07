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
    service_type_display = serializers.CharField(source='get_service_type_display', read_only=True)
    student_name = serializers.CharField(source='student.name', read_only=True)
    consultant_name = serializers.CharField(source='student.consultant.username', read_only=True)
    student_id = serializers.IntegerField(source='student.id', read_only=True)
    
    class Meta:
        model = ServiceOrder
        fields = '__all__'
        read_only_fields = ['id', 'payment_status', 'created_at', 'updated_at',
                           'payment_status_display', 'service_type_display', 
                           'payments', 'student_name', 'consultant_name', 'student_id',
                           'paid_amount']  # WF-CONTRACT-20261007-src(W-1): 只读派生字段，唯一真相来源=payments 汇总
    
    def validate_total_amount(self, value):
        if value <= 0:
            raise serializers.ValidationError("订单总额必须大于0")
        return value
    
    def validate(self, attrs):
        # WF-CONTRACT-20261007-src(W-1): 契约显式条款——宁可报错，不静默丢弃
        if 'paid_amount' in self.initial_data:
            raise serializers.ValidationError({
                'paid_amount': '已付金额为只读派生字段（由支付记录汇总），请通过“新增支付记录”接口变更。'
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
