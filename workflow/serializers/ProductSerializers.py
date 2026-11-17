from decimal import Decimal, InvalidOperation

from rest_framework import serializers

from common.province import PROVINCE_LABEL, normalize_province

from ..models import ServiceProduct
from ..models.ProductModel import EXAM_TYPE_LABELS, EXAM_TYPES


class ServiceProductSerializer(serializers.ModelSerializer):
    exam_types_display = serializers.SerializerMethodField()
    provinces_display = serializers.SerializerMethodField()
    final_price = serializers.SerializerMethodField()

    class Meta:
        model = ServiceProduct
        fields = '__all__'
        read_only_fields = [
            'id', 'created_at', 'updated_at',
            'exam_types_display', 'provinces_display', 'final_price',
        ]
        # 唯一性由 validate_name() 统一校验并给出业务文案；
        # 保留 DRF 自动 UniqueValidator 会让默认模板抢先，用户看不到「已存在同名产品」。
        extra_kwargs = {'name': {'validators': []}}

    def get_exam_types_display(self, obj):
        return obj.exam_type_names()

    def get_provinces_display(self, obj):
        return [PROVINCE_LABEL.get(code, code) for code in (obj.provinces or [])]

    def get_final_price(self, obj):
        """按列表 query 的 province／exam_type 解析出的实际定价；未配置返回 None。

        产品管理页不带这两个参数（每行展示自己的档位区间），此时返回 None；
        新建订单带参数调用，前端直接拿它带出总额，**不要**在前端重写优先级。
        """
        ctx = self.context or {}
        province = ctx.get('price_province') or ''
        exam_type = ctx.get('price_exam_type') or ''
        if not province or not exam_type:
            return None
        amount = obj.resolve_price(province, exam_type)
        return None if amount is None else f'{amount:.2f}'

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

    def validate_exam_types(self, value):
        if not isinstance(value, list):
            raise serializers.ValidationError('适用考试类型格式不正确')
        cleaned = []
        for item in value:
            code = item.strip().upper() if isinstance(item, str) else ''
            if code not in EXAM_TYPES:
                raise serializers.ValidationError(f'不支持的适用考试类型：{item}')
            if code not in cleaned:
                cleaned.append(code)
        if not cleaned:
            raise serializers.ValidationError('请至少选择一个适用考试类型')
        return cleaned

    def validate_service_content(self, value):
        return value or ''

    def validate(self, attrs):
        instance = self.instance
        # 仅更新时才能跳过：新建请求即使一个定价字段都没带，也必须走完整校验，
        # 否则「只发名称」就能落库一个空省份／空类型的产品。
        if instance is not None and not any(
            key in attrs for key in ('provinces', 'exam_types', 'price_rules')
        ):
            return attrs

        provinces = attrs.get('provinces', instance.provinces if instance else []) or []
        exam_types = attrs.get('exam_types', instance.exam_types if instance else []) or []
        rules = attrs.get('price_rules', instance.price_rules if instance else [])
        # 模型字段带 default ⇒ DRF 不强制；键缺失时字段校验器不执行，必须在这里兜住。
        if not provinces:
            raise serializers.ValidationError({'provinces': '请至少选择一个服务省份'})
        if not exam_types:
            raise serializers.ValidationError({'exam_types': '请至少选择一个适用考试类型'})

        # 江苏省只有普通高考、没有高职分类考试
        if 'JS' in provinces and exam_types != ['GK']:
            raise serializers.ValidationError({
                'exam_types': '产品若面向江苏考生提供服务，则考试类型需固定为普通高考。',
            })

        cleaned, seen = [], set()
        for index, rule in enumerate(rules or [], start=1):
            if not isinstance(rule, dict):
                raise serializers.ValidationError({'price_rules': f'第 {index} 档定价格式不正确'})
            code = normalize_province(rule.get('province')) or ''
            if not code:
                raise serializers.ValidationError({
                    'price_rules': f'第 {index} 档定价没有指定服务省份',
                })
            if code not in provinces:
                raise serializers.ValidationError({
                    'price_rules': f'第 {index} 档定价的省份不在该产品的服务省份内',
                })
            rule_exam = (rule.get('exam_type') or '').strip().upper()
            if not rule_exam:
                raise serializers.ValidationError({
                    'price_rules': f'第 {index} 档定价没有指定考试类型',
                })
            if rule_exam not in exam_types:
                raise serializers.ValidationError({
                    'price_rules': f'第 {index} 档定价的考试类型超出该产品的适用范围',
                })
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

        # 强制全覆盖：服务省份 × 适用考试类型的笛卡尔积，一档不能缺
        missing = [
            (p, e) for p in provinces for e in exam_types if (p, e) not in seen
        ]
        if missing:
            labels = '、'.join(
                f'{PROVINCE_LABEL.get(p, p)} · {EXAM_TYPE_LABELS.get(e, e)}' for p, e in missing[:3]
            )
            more = '' if len(missing) <= 3 else f' 等 {len(missing)} 档'
            raise serializers.ValidationError({
                'price_rules': f'还有未定价的组合：{labels}{more}。请为每个省份与考试类型的组合填写金额。',
            })

        attrs['price_rules'] = cleaned
        return attrs
