# -*- coding: utf-8 -*-
"""DATA-9 回归测试 —— 地域候选集三层失真（D/T/N/R 四组判据自动化版）。

分层与运行环境：
- D/R 组（查询层）：真库（--keepdb 测试库）造数后跑 ORM 断言；R1 是反向断言——
  未显式清排序的旧写法必须失败，证明本测试真能抓回归（VERIFY-16/23）；
- T/N 组（渲染/归一层）：mock CacheManager 命中态钉死假词表——不查库、
  🔴 绝不读写生产 Redis（DATA-10 测试与业务共享 Redis，本测试不扩大暴露面）。

判据映射：D1–D4=查询层；T1–T4=候选完整性（假词表 >15 省 / >30 城，福建、
福州刻意放在旧截断线之外）；N1–N9=闭集归一与回写；R1–R5=反向断言。
"""
import copy
import json
import re
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from ai_analysis.services.QwenAnalyzer import QwenDemandAnalyzer, _strip_admin_suffix
from common.utils.CacheManager import CacheManager
from core_data.models import University

# ---------- 假词表（封闭、自足、可钉死断言） ----------
# 15 个 S 开头填充项 + 福建压在第 16 位：旧 [:15] 必丢福建（与真实库拼音序同理）
FAKE_PROVINCES = ['S%02d' % i for i in range(1, 16)] + ['福建', '浙江', '广西', '内蒙古', '上海', '北京']
# 30 个 C 开头填充项 + 福州压在第 31 位：旧 [:30] 必丢福州/厦门/泉州/漳州
FAKE_CITIES = ['C%03d' % i for i in range(1, 31)] + ['福州', '厦门', '泉州', '漳州', '本溪', '黔东南苗族侗族自治州']

# 专业目录索引的假值：_make_analyzer 用它短路 get_major_index()，
# 避免其走 django.core.cache 未命中后查 MajorCatalog（SimpleTestCase 禁库）
FAKE_MAJOR_INDEX = {
    'names': {}, 'subs': {}, 'cats': set(),
    'sub_majors': {}, 'cat_order': [], 'sub_order': {},
}


def _make_analyzer():
    """零 DB、零 Redis 构造分析器：CacheManager 走假 store，专业目录索引直接打桩。"""
    store = {
        CacheManager.get_key('core_data', 'major', 'category_map'): {
            '计算机类': [{'name': '软件工程', 'sub_category': '软件工程'}],
        },
        CacheManager.get_key('core_data', 'university', 'region_map'): {
            'provinces': list(FAKE_PROVINCES),
            'cities': list(FAKE_CITIES),
            'region_types': {},
            'city_types': {},
        },
    }
    with patch.object(CacheManager, 'get', side_effect=lambda k, *a, **kw: store.get(k)), \
         patch.object(CacheManager, 'set', return_value=True), \
         patch('ai_analysis.services.QwenAnalyzer.get_major_index',
               return_value=FAKE_MAJOR_INDEX):
        return QwenDemandAnalyzer()


class RegionNormalizeHelperMixin:
    def _validate_regions(self, items):
        qa = _make_analyzer()
        out = qa._validate_and_enhance_data(
            {'region_preference': copy.deepcopy(items)}, '测试需求文本', 2026)
        return out['region_preference']


# ======================================================================
# D/R 组 —— L1 查询层（真库造数：R2 要求 ≥3 省 × 各 ≥2 校）
# ======================================================================
class RegionDistinctQueryTest(TestCase):
    SEED = [
        ('10001', '福建', '福州'), ('10002', '福建', '厦门'),
        ('10003', '浙江', '杭州'), ('10004', '浙江', '杭州'),
        ('10005', '上海', '本溪'), ('10006', '上海', '泉州'),
        ('10007', '北京', '漳州'), ('10008', '北京', '黔东南苗族侗族自治州'),
    ]

    @classmethod
    def setUpTestData(cls):
        for code, region, city in cls.SEED:
            University.objects.create(school_code=code, name='院校%s' % code,
                                      governing_body='省教育厅', region=region, city=city)

    # D1/D2/R3/R4：order_by(字段) 版 distinct 生效、确定有序、内容正确
    def test_D1_D2_distinct_effective(self):
        provinces = list(University.objects.order_by('region')
                         .values_list('region', flat=True).distinct())
        cities = list(University.objects.order_by('city')
                      .values_list('city', flat=True).distinct())
        self.assertGreater(len(provinces), 0)                      # R3 防空
        self.assertEqual(len(provinces), len(set(provinces)))      # R3 防重复
        self.assertEqual(len(provinces), 4)                        # D1（造数口径）
        self.assertIn('福建', provinces)                            # R4 防「数量对内容错」
        self.assertGreater(len(cities), 0)
        self.assertEqual(len(cities), len(set(cities)))
        self.assertEqual(len(cities), 7)                           # D2：8 行去重后 7 城（杭州×2）

    # D3：SQL 不含 school_code（DISTINCT 未被默认排序拖走）
    def test_D3_sql_free_of_school_code(self):
        sql = str(University.objects.order_by('region')
                  .values_list('region', flat=True).distinct().query)
        self.assertIn('DISTINCT', sql)
        self.assertNotIn('school_code', sql)

    # D4：连续 3 次执行逐位相等（含顺序）⇒ 确定性成立
    def test_D4_deterministic(self):
        runs = [list(University.objects.order_by('region')
                     .values_list('region', flat=True).distinct()) for _ in range(3)]
        self.assertEqual(runs[0], runs[1])
        self.assertEqual(runs[1], runs[2])

    # R1：反向断言——未清排序的旧写法必须失败（行数 > 唯一值数）
    def test_R1_old_query_form_must_fail(self):
        bad = list(University.objects.values_list('region', flat=True).distinct())
        self.assertGreater(len(bad), len(set(bad)),
                           '旧写法竟然去重成功 ⇒ Meta.ordering 变了或本测试失去抓回归能力')

    # R2：造数形态自检（≥3 个不同省份 × 各 ≥2 所院校，防「行数=唯一数」假绿）
    def test_R2_seed_shape(self):
        per_region = {}
        for _, region, _ in self.SEED:
            per_region[region] = per_region.get(region, 0) + 1
        self.assertGreaterEqual(len(per_region), 3)
        self.assertTrue(all(v >= 2 for v in per_region.values()))
        self.assertEqual(University.objects.count(), sum(per_region.values()))


# ======================================================================
# T 组 —— L2 候选完整性（不截断；假词表 >15/30，福建/福州在截断线外）
# ======================================================================
class RegionPromptCandidateTest(RegionNormalizeHelperMixin, SimpleTestCase):
    def _rendered_line(self, prompt, label):
        m = re.search(r'【%s】：(.*)' % label, prompt)
        self.assertIsNotNone(m, '渲染缺段：%s' % label)
        return [x.strip() for x in m.group(1).split(',')]

    def test_T1_T2_provinces_full(self):
        prompt = _make_analyzer()._build_prompt('想读公办专科，福建，福州或厦门', 2026)
        provinces = self._rendered_line(prompt, '可选省份')
        self.assertEqual(len(provinces), len(FAKE_PROVINCES))      # T2：21 全给
        self.assertEqual(provinces, FAKE_PROVINCES)                # 不截断 + 保序
        self.assertIn('福建', prompt)                              # T1（旧 [:15] 必失败）
        self.assertIn('S15', provinces)                             # 截断线两侧都在

    def test_T3_T4_cities_full(self):
        prompt = _make_analyzer()._build_prompt('想读公办专科，福建，福州或厦门', 2026)
        cities = self._rendered_line(prompt, '可选城市')
        self.assertEqual(len(cities), len(FAKE_CITIES))            # T4：36 全给
        self.assertEqual(cities, FAKE_CITIES)
        for c in ('福州', '厦门', '泉州', '漳州'):                  # T3 四城全含
            self.assertIn(c, cities)


# ======================================================================
# N 组 + R5 —— L2' 闭集归一与回写（含「本省→本溪」陷阱固化）
# ======================================================================
class RegionNormalizeWritebackTest(RegionNormalizeHelperMixin, SimpleTestCase):
    def test_N1_prv_suffix_strip(self):
        out = self._validate_regions([{'prv': '福建省', 'pri': 1}])
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]['prv'], '福建')                    # 严格等值
        self.assertEqual(out[0]['lvl'], 'PV')

    def test_N2_cty_suffix_strip(self):
        out = self._validate_regions([{'cty': '福州市', 'pri': 1}])
        self.assertEqual(out[0]['cty'], '福州')
        self.assertEqual(out[0]['lvl'], 'PV')

    def test_N3_both_ci(self):
        out = self._validate_regions([{'prv': '福建省', 'cty': '厦门市', 'pri': 1}])
        self.assertEqual(out[0]['prv'], '福建')
        self.assertEqual(out[0]['cty'], '厦门')
        self.assertEqual(out[0]['lvl'], 'CI')

    def test_N4_prefix_path(self):
        out = self._validate_regions([{'prv': '广西壮族自治区', 'pri': 1}])
        self.assertEqual(out[0]['prv'], '广西')                    # 单向前缀回退

    def test_N5_strip_path(self):
        out = self._validate_regions([{'prv': '内蒙古自治区', 'pri': 1}])
        self.assertEqual(out[0]['prv'], '内蒙古')

    def test_N6_exact_long_name(self):
        out = self._validate_regions([{'prv': '福建', 'cty': '黔东南苗族侗族自治州', 'pri': 1}])
        self.assertEqual(out[0]['cty'], '黔东南苗族侗族自治州')     # 长州名原样（exact）
        self.assertEqual(out[0]['lvl'], 'CI')

    def test_N7_and_R5_bensheng_never_benxi(self):
        self.assertEqual(self._validate_regions([{'prv': '本省'}]), [])
        self.assertEqual(self._validate_regions([{'cty': '本省'}]), [])
        qa = _make_analyzer()                                       # R5：直接钉死归一函数
        self.assertIsNone(qa._normalize_region_name('本省', FAKE_CITIES, qa._city_norm))
        self.assertIsNone(qa._normalize_region_name('本市', FAKE_CITIES, qa._city_norm))
        self.assertNotIn('本溪', json.dumps(
            self._validate_regions([{'prv': '本省', 'cty': '本省'}]), ensure_ascii=False))

    def test_N8_negative_words_rejected(self):
        self.assertEqual(self._validate_regions([{'cty': '东北'}]), [])
        self.assertEqual(self._validate_regions([{'prv': '南方'}]), [])

    def test_N9_no_dirty_residue_in_writeback(self):
        out = self._validate_regions([{'prv': '福建省', 'pri': 1}])
        self.assertNotIn('省', json.dumps(out, ensure_ascii=False))   # 无「省」字残留

    def test_behavior_change_prv_dirty_cleared_when_cty_valid(self):
        # 改前：prv 脏值原样保留；改后：prv 置 None（脏值清除），lvl 仍为 PV
        out = self._validate_regions([{'prv': '外省', 'cty': '福州'}])
        self.assertEqual(len(out), 1)
        self.assertIsNone(out[0]['prv'])
        self.assertEqual(out[0]['cty'], '福州')
        self.assertEqual(out[0]['lvl'], 'PV')
        self.assertNotIn('外省', json.dumps(out, ensure_ascii=False))


# ---------- 剥后缀纯函数：幂等与边界 ----------
class StripAdminSuffixTest(SimpleTestCase):
    def test_basic(self):
        self.assertEqual(_strip_admin_suffix('福建省'), '福建')
        self.assertEqual(_strip_admin_suffix('福州市'), '福州')
        self.assertEqual(_strip_admin_suffix('内蒙古自治区'), '内蒙古')
        self.assertEqual(_strip_admin_suffix('广西壮族自治区'), '广西壮族')   # 交前缀回退处理
        self.assertEqual(_strip_admin_suffix('上海'), '上海')                  # 幂等
        self.assertEqual(_strip_admin_suffix('福建'), '福建')
        self.assertEqual(_strip_admin_suffix('市'), '市')                      # 剥完为空 ⇒ 原样
        self.assertEqual(_strip_admin_suffix(''), '')
        self.assertEqual(_strip_admin_suffix(None), '')
