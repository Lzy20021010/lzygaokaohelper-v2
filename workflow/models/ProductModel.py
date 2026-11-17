from decimal import Decimal, InvalidOperation

from django.db import models

from common.province import PROVINCE_LABEL, normalize_province

# 考试类型闭集（与 Student.exam_type 同码）
EXAM_TYPES = ('GK', 'VE')

# 考试类型中文名：序列化器 exam_types_display 与订单校验文案共用这一处
EXAM_TYPE_LABELS = {'GK': '普通高考', 'VE': '高职分类考试'}


class ServiceProduct(models.Model):
    """服务产品（订单可选项）。

    口径见 00_项目管理/产品管理定价改造口径_20261117_v1.md（替代立项 §三 的定价相关三条）：
      - 订单 total_amount 即快照价，本表 price_rules 只作新建订单时带出的默认值，
        产品日后调价不影响已开订单；
      - 定价粒度＝「一个省份 × 一个考试类型」，且必须覆盖服务省份 × 适用考试类型的全部组合
        （序列化器强制全覆盖，缺档直接 400）——**没有基础定价兜底**；
      - allow_repeat=False 时，同一考生已有未退款订单则拒绝再开；
      - is_active=False 为停用：存量订单仍可追溯；有订单的产品不允许物理删除。
      - name 的唯一性＝（name, valid_year）：不同年度允许同名，同一年度内不允许；
      - valid_year／order_start_date／order_end_date 三者必填，建单时与考生的
        admission_year／order_date 交叉校验（落在 OrderSerializer，不在本模型）。
    """

    name = models.CharField('产品名称', max_length=60)  # 唯一性＝名称＋有效招生年份，见 Meta.constraints
    # 一个产品对应一个招生年份；每年更新＝新建一条，名称可沿用（Lzy 2026-11-17）
    # 前端由列表顶部的年份筛选决定，界面上只读；接口侧仍必填
    valid_year = models.PositiveIntegerField('有效招生年份', db_index=True)
    # 有效接单起止时间：含首尾，与 Student.order_date（DateField）同口径
    # 必须落在「招生年度及其前一年」之内（2027 年度 ⇒ 2026-01-01 ~ 2027-12-31），校验在序列化器
    order_start_date = models.DateField('有效接单开始时间')
    order_end_date = models.DateField('有效接单结束时间')
    service_content = models.TextField('服务内容', blank=True, default='')
    # 存代码：['FJ', 'JS']；展示用 provinces_display（序列化器给中文）
    provinces = models.JSONField('服务省份', default=list)
    # 存代码：['GK', 'VE']；非空，界面无「不限」。含江苏时只能是 ['GK']
    exam_types = models.JSONField('适用考试类型', default=list)
    # [{'province': 'FJ', 'exam_type': 'GK', 'price': '2400.00'}]
    # 两个维度都必须有具体值：省 × 类型的笛卡尔积需全覆盖，序列化器强校验。
    price_rules = models.JSONField('分档定价', default=list, blank=True)
    allow_repeat = models.BooleanField('支持多次开单', default=False)
    is_active = models.BooleanField('启用状态', default=True, db_index=True)

    created_at = models.DateTimeField('创建时间', auto_now_add=True)
    updated_at = models.DateTimeField('更新时间', auto_now=True)

    class Meta:
        verbose_name = '服务产品'
        verbose_name_plural = '服务产品'
        ordering = ('id',)  # 不要改排序：本笔不动列表顺序
        constraints = [
            models.UniqueConstraint(
                fields=('name', 'valid_year'),
                name='uniq_product_name_year',
            ),
        ]

    def __str__(self):
        return self.name

    def exam_type_names(self):
        """考试类型中文名列表，供序列化器与订单校验文案共用。"""
        return [EXAM_TYPE_LABELS.get(code, code) for code in (self.exam_types or [])]

    def resolve_price(self, province='', exam_type=''):
        """按（省份 × 考试类型）解析实际定价；未配置时返回 None。

        粒度＝一个省份 × 一个考试类型，一个组合一个格。
        序列化器保证合法产品的每个组合都有档位，因此这里只做精确匹配，
        **不再有「同省不限类型／不限省限类型／基础定价」三级回退**（price 列已删除）。
        省份入参接受代码及大小写变体（'fj' / 'FJ'），**不接受中文**。
        """
        want_p = normalize_province(province) or ''
        want_e = (exam_type or '').strip().upper()
        if not want_p or not want_e:
            return None
        for rule in self.price_rules or []:
            if not isinstance(rule, dict):
                continue
            rule_p = normalize_province(rule.get('province')) or ''
            rule_e = (rule.get('exam_type') or '').strip().upper()
            if (rule_p, rule_e) != (want_p, want_e):
                continue
            try:
                return Decimal(str(rule.get('price')))
            except (InvalidOperation, TypeError, ValueError):
                continue
        return None
