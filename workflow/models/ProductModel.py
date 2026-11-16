from decimal import Decimal, InvalidOperation

from django.db import models

from common.province import PROVINCE_LABEL, normalize_province

# 考试类型闭集（与 ServiceOrder.service_type 的派生口径同源）
EXAM_TYPES = ('GK', 'VE')


class ServiceProduct(models.Model):
    """服务产品（订单可选项）。

    口径见 00_项目管理/产品管理立项_20261116_v1.md §三／§二.1：
      - 订单 total_amount 即快照价，本表 price／price_rules 只作新建订单时带出的默认值，
        产品日后调价不影响已开订单（§三 ④）；
      - 定价粒度为「一个省份 × 一个考试类型」，price_rules 每条就是这样一个格；
        任一维度留空表示该维度不限（同省不限类型＝province 有值、exam_type 留空）；
      - allow_repeat=False 时，同一考生已有未退款订单则拒绝再开（§三 ②③）；
      - is_active=False 为停用：存量订单仍可追溯；有订单的产品不允许物理删除（§三 ⑦）。
    """

    EXAM_TYPE_CHOICES = (('GK', '普通高考'), ('VE', '高职分类考试'))

    name = models.CharField('产品名称', max_length=60, unique=True)
    service_content = models.TextField('服务内容', blank=True, default='')
    # 存代码：['FJ', 'JS']；展示用 provinces_display（序列化器给中文）
    provinces = models.JSONField('服务省份', default=list)
    exam_type = models.CharField(
        '适用考试类型', max_length=2, choices=EXAM_TYPE_CHOICES, blank=True, default='',
        help_text='留空表示不限考试类型；服务省份含江苏时只能是 GK',
    )
    price = models.DecimalField(
        '基础定价', max_digits=8, decimal_places=2, default=0,
        help_text='未命中任何分档定价时使用',
    )
    # [{'province': 'FJ'|'JS'|'', 'exam_type': 'GK'|'VE'|'', 'price': '1980.00'}]
    # 两个维度都留空的规则无意义（等价于基础定价），序列化器直接拒绝。
    price_rules = models.JSONField('分档定价', default=list, blank=True)
    allow_repeat = models.BooleanField('支持多次开单', default=False)
    is_active = models.BooleanField('启用状态', default=True, db_index=True)

    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '服务产品'
        verbose_name_plural = '服务产品'
        ordering = ('id',)

    def __str__(self):
        return self.name

    def resolve_price(self, province='', exam_type=''):
        """按（省份 × 考试类型）解析实际定价。

        一个省份 × 一个考试类型＝一个格：福建要按 GK／VE 分别定价时，
        就写两条 {province:'FJ', exam_type:'GK'} 与 {province:'FJ', exam_type:'VE'}。

        匹配优先级：精确 (province, exam_type) → 同省不限类型 (province, '')
        → 不限省但限类型 ('', exam_type) → 都不中则回落基础定价 price。
        省份入参接受代码及大小写变体（'fj' / 'FJ'），**不接受中文**。
        """
        want_p = normalize_province(province) or ''
        want_e = (exam_type or '').strip().upper()
        rules = self.price_rules or []
        candidates = [(want_p, want_e)]
        if want_e:
            candidates.append((want_p, ''))
        if want_p and want_e:
            candidates.append(('', want_e))
        for want in candidates:
            if not any(want):
                continue
            for rule in rules:
                if not isinstance(rule, dict):
                    continue
                rule_p = normalize_province(rule.get('province')) or ''
                rule_e = (rule.get('exam_type') or '').strip().upper()
                if (rule_p, rule_e) != want:
                    continue
                try:
                    return Decimal(str(rule.get('price')))
                except (InvalidOperation, TypeError, ValueError):
                    continue
        return self.price
