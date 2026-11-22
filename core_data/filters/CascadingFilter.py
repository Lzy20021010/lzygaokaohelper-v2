"""Admin 列表筛选器联动收窄基类（BE-W22-01）。

候选值口径：把「其余所有已选筛选条件」应用到 changelist 结果集后，再取本字段的去重值。
⇒ 任意字段组合下，每个筛选项只呈现当前条件仍存在的候选。

两条硬约束（改动前务必读完）：
1. 本基类**不得**定义名为 choices 的类属性。Django 的 ListFilter.choices(self, changelist)
   是方法，同名类属性会把它覆盖掉，列表页渲染即 TypeError。静态候选请用 static_choices。
2. _other_filters_qs() **不得**用 spec(request, params, model, model_admin) 正常实例化其它
   筛选器：SimpleListFilter.__init__ 会立即调用 self.lookups()，而 lookups() 又要实例化其余
   筛选器，互相实例化即无限递归。也不能传普通 dict：__init__ 对 params 取 value[-1]，只有
   QueryDict 的列表值才是完整值。故改用 object.__new__ 造轻量实例并直写 used_parameters。
"""
from django.contrib import admin


class CascadingFilter(admin.SimpleListFilter):
    """联动收窄筛选器基类。

    子类必须给出：
      field          —— 本筛选项在 queryset 上的字段路径（可含 __ 关系跳转）
      parameter_name —— 查询参数名
    可选：
      static_choices —— 静态候选 ((code, label), ...)；None 表示取库内实际值
      gbk_sort       —— 动态值是否按 GBK 拼音序排列（中文地区/城市用）
    """

    field = None
    static_choices = None
    gbk_sort = False

    def lookups(self, request, model_admin):
        values = self._other_filters_qs(request, model_admin).values_list(
            self.field, flat=True
        ).distinct()
        if self.static_choices is not None:
            present = {v for v in values if v not in (None, '')}
            return [(code, label) for code, label in self.static_choices if code in present]
        unique = {v for v in values if v not in (None, '')}
        if self.gbk_sort:
            ordered = sorted(unique, key=lambda x: str(x).encode('gbk', 'ignore'))
        else:
            ordered = sorted(unique)
        return [(v, v) for v in ordered]

    def queryset(self, request, queryset):
        value = self.value()
        if not value:
            return queryset
        return queryset.filter(**{self.field: value})

    def _other_filters_qs(self, request, model_admin):
        """把除自身以外的全部已选筛选器应用到结果集。"""
        base = getattr(request, '_cascading_base_qs', None)
        if base is None:
            base = model_admin.get_queryset(request)
            request._cascading_base_qs = base
        applied = []
        for spec in model_admin.get_list_filter(request):
            if not (isinstance(spec, type) and issubclass(spec, admin.SimpleListFilter)):
                continue
            if spec is type(self):
                continue
            name = getattr(spec, 'parameter_name', None)
            if not name or not getattr(spec, 'field', None):
                continue
            raw = request.GET.get(name)
            if not raw:
                continue
            applied.append((name, raw, self._probe_filter(spec, request, model_admin, raw)))
        memo = getattr(request, '_cascading_qs_memo', None)
        if memo is None:
            memo = {}
            request._cascading_qs_memo = memo
        key = tuple(sorted((name, raw) for name, raw, _ in applied))
        qs = memo.get(key)
        if qs is None:
            qs = base
            for _, _, probe in applied:
                qs = probe.queryset(request, qs)
            memo[key] = qs
        return qs

    @staticmethod
    def _probe_filter(spec, request, model_admin, raw):
        """构造只用于复用 value()/queryset() 的轻量实例，绕过会急切调用 lookups() 的 __init__。"""
        probe = object.__new__(spec)
        probe.request = request
        probe.model_admin = model_admin
        probe.model = model_admin.model
        probe.used_parameters = {spec.parameter_name: raw}
        return probe
