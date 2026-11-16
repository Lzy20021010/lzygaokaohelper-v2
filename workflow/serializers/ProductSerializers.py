from decimal import Decimal, InvalidOperation

from rest_framework import serializers

from common.province import PROVINCE_LABEL, normalize_province

from ..models import ServiceProduct
from ..models.ProductModel import EXAM_TYPES


class ServiceProductSerializer(serializers.ModelSerializer):
    exam_type_display = serializers.CharField(source='get_exam_type_display', read_only=True)
    provinces_display = serializers.SerializerMethodField()
    final_price = serializers.SerializerMethodField()

    class Meta:
        model = ServiceProduct
        fields = '__all__'
        read_only_fields = [
            'id', 'created_at', 'updated_at',
            'exam_type_display', 'provinces_display', 'final_price',
        ]
        # 唯一性由 validate_name() 统一校验并给出业务文案；
        # 保留 DRF 自动 UniqueValidator 会让默认模板抢先，用户看不到「已存在同名产品」。
        extra_kwargs = {'name': {'validators': []}}

    def get_provinces_display(self, obj):
        return [PROVINCE_LABEL.get(code, code) for code in (obj.provinces or [])]

    def get_final_price(self, obj):
        """按列表 query 的 province／exam_type 解析出的实际定价。

        产品管理页不带这两个参数（每行要显示基础定价），此时返回 None；
        新建订单带参数调用，前端直接拿它带出总额，**不要**在前端重写一遍优先级。
        """
        ctx = self.context or {}
        province = ctx.get('price_province') or ''
        exam_type = ctx.get('price_exam_type') or ''
        if not province and not exam_type:
            return None
        return f'{obj.resolve_price(province, exam_type):.2f}'

    def validate_name(self, value):
        value = (value or '').strip()
        if not value:
            raise serializers.ValidationError('产品名称不能为空')
        qs = ServiceProduct.objects.filter(name=value)
        if self.instance is not None:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise serializers.ValidationError('已存在同名产品')
        return value

    def validate_provinces(self, value):
        if not isinstance(value, list):
            raise serializers.ValidationError('服务省份格式不正确')
        cleaned = []
        for item in value:
            code = normalize_province(item)
            if code is None:
                raise serializers.ValidationError(f'不支持的服务省份：{item}')
            if code not in cleaned:
                cleaned.append(code)
        if not cleaned:
            raise serializers.ValidationError('请至少选择一个服务省份')
        return cleaned

    def validate_service_content(self, value):
        return value or ''

    def validate_price(self, value):
        if value is None or value < 0:
            raise serializers.ValidationError('产品定价不能为负数')
        return value

    def validate(self, attrs):
        instance = self.instance
        provinces = attrs.get('provinces', instance.provinces if instance else []) or []
        exam_type = (attrs.get('exam_type', instance.exam_type if instance else '') or '').upper()
        rules = attrs.get('price_rules', instance.price_rules if instance else [])

        if exam_type not in ('', *EXAM_TYPES):
            raise serializers.ValidationError({'exam_type': '适用考试类型取值不正确'})

        # 江苏省只有普通高考、没有高职分类考试 ⇒ 服务省份含江苏的产品只能配 GK（Lzy 2026-11-16 21:4x）
        if 'JS' in provinces and exam_type != 'GK':
            raise serializers.ValidationError({
                'exam_type': '服务省份包含江苏时，适用考试类型只能选择「普通高考」。',
            })

        # 分档定价：省份 × 考试类型，任一维度留空＝该维度不限；两维都空等价于基础定价，直接拒绝
        allowed_exam = {'', *EXAM_TYPES} if exam_type == '' else {'', exam_type}
        cleaned, seen = [], set()
        for index, rule in enumerate(rules or [], start=1):
            if not isinstance(rule, dict):
                raise serializers.ValidationError({'price_rules': f'第 {index} 档定价格式不正确'})
            raw_province = rule.get('province') or ''
            code = normalize_province(raw_province)
            if raw_province and code is None:
                raise serializers.ValidationError({'price_rules': f'第 {index} 档定价的服务省份不被支持'})
            code = code or ''
            rule_exam = (rule.get('exam_type') or '').strip().upper()
            if rule_exam not in ('', *EXAM_TYPES):
                raise serializers.ValidationError({'price_rules': f'第 {index} 档定价的考试类型不被支持'})
            if not code and not rule_exam:
                raise serializers.ValidationError({
                    'price_rules': f'第 {index} 档定价没有指定省份或考试类型；统一价请直接填「基础定价」。',
                })
            if code and code not in provinces:
                raise serializers.ValidationError({
                    'price_rules': f'第 {index} 档定价的省份不在该产品的服务省份内',
                })
            if rule_exam and rule_exam not in allowed_exam:
                raise serializers.ValidationError({
                    'price_rules': f'第 {index} 档定价的考试类型超出该产品的适用范围',
                })
            # 档位粒度＝「一个省份 × 一个考试类型」：同省限类型（FJ+GK、FJ+VE 各一档）
            # 与同省不限类型（FJ 一档、exam_type 留空）都靠这一个格表达。
            try:
                amount = Decimal(str(rule.get('price')))
            except (InvalidOperation, TypeError, ValueError):
                raise serializers.ValidationError({'price_rules': f'第 {index} 档定价的金额不正确'})
            if amount < 0:
                raise serializers.ValidationError({'price_rules': f'第 {index} 档定价不能为负数'})
            key = (code, rule_exam)
            if key in seen:
                raise serializers.ValidationError({
                    'price_rules': f'第 {index} 档定价与前面的「省份＋考试类型」组合重复',
                })
            seen.add(key)
            cleaned.append({'province': code, 'exam_type': rule_exam, 'price': f'{amount:.2f}'})

        # 只在相关字段真的被写入时才回写，避免 PATCH is_active 也触发一次无意义的保存
        if any(key in attrs for key in ('provinces', 'exam_type', 'price_rules')):
            attrs['price_rules'] = cleaned
        return attrs
