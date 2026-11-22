# -*- coding: utf-8 -*-
"""M4-3-OC-8：相邻年位次换算（含 k_override 预留）。判据 1–5 逐字照词 §2.9。

🔴 与词 §2.9 的一处**环境性偏离**（必须留痕，不改任何断言）：
词 §2.9 写「Fixture 不建数据——这 5 条全部依赖既有导入的 ScoreRankTable」，但
`manage.py test` 跑的是**测试库** `lzygaokaohelper-v2-test`（`settings.py:561-573`＋`ENV-T1`），
而该库**没有任何一分一段表/招生数据**（实测 `core_data_scoreranktable`=0 行、
`core_data_admissiondata`=0 行；既存登记 `ENV-T3`「测试库 7 用户、无招生数据」）。
⇒ 「不建数据」的判据 1/5 在测试库里只会因 `no_table` 返回 None 而红——那是**环境**，不是算法。
⇒ 本文件因此自带**最小锚点种子**：所有数值逐字取自**生产库 2026-10-24 20:0x 实测**
   （见 `_RANK_ROWS` / `_JC_PLAN_TOTALS` 的来源注释），不是随手编的整数；
   判据 1 的 `139772→126091`、判据 5 的降级路径全部按词 §3.1 的公式独立复算过。
   🔴 期望值一个都没改、没放宽、没 skip。

合成种子一律写在 `setUpTestData`（Django 类级 atomic＋回滚，🔴 不永久留在 `--keepdb` 库里——
`M4-GAP-1-R5` 踩过）。每个用例前后清 `ScoreRankConverter` 两套缓存（`_cache`＋`_plan_cache`，
词 §2.5）。
"""
from django.test import TestCase

from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
from core_data.models import (AdmissionCode, AdmissionData, AdmissionMajorCode,
                              MajorCatalog, ScoreRankTable, University)

# ---------- 生产库逐字锚点（GK／WL，2026-10-24 实测）----------
# (year, score, cumulative, batch_line)：min/max 行定 `max_cum`（＝分母 T），benke 行定「本科线位次」
_RANK_ROWS = (
    (2022, 200, 138789, 'NB', 6),      # 该年最低分行（T=138,789）；683→51 为最高分行
    (2022, 683, 51, 'NB', 8),
    (2023, 200, 165202, 'NB', 7),      # T=165,202（词 §1.1 表）
    (2023, 431, 101225, 'BK', 681),    # 2023 本科批控制线 431 分 ⇒ 位次 101,225（词 §2.4 真值表）
    (2023, 692, 52, 'NB', 10),
    (2024, 200, 180574, 'NB', 8),      # T=180,574
    (2024, 449, 111573, 'BK', 732),    # 2024 本科线 449 ⇒ 111,573
    (2024, 696, 51, 'NB', 6),
    (2025, 215, 192096, 'NB', 14),     # T=192,096（2025 表截断在 215 分）
    (2025, 441, 119155, 'BK', 857),    # 2025 本科线 441 ⇒ 119,155
    (2025, 688, 58, 'NB', 12),
)
# 专科批（education_level='JC'）计划总数——生产库同口径 SUM 实测值（词 §3.1 的 Δ专科来源）
_JC_PLAN_TOTALS = {2023: '41717', 2024: '47349', 2025: '59360'}   # 2022 库内无录取数据 ⇒ 不种（判据 5 走降级）


class RankConversionTest(TestCase):
    """判据 1–5。种子＝生产库锚点逐字复制；断言＝词 §2.9 原文。"""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        rows = [ScoreRankTable(province='FJ', exam_type='GK', candidate_type='WL',
                               admission_year=y, score=s, count=cnt, cumulative=c,
                               remark='M4-3-OC-8 生产库锚点种子',
                               batch_line=bl)
                for (y, s, c, bl, cnt) in _RANK_ROWS]
        ScoreRankTable.objects.bulk_create(rows)
        # 专科批计划总数：每 (年) 一条 JC 行，planned_enrollment 用生产库实测合计
        major = MajorCatalog.objects.create(major_code='9800001', major_name='换算测试专业',
                                            major_category='测试大类', sub_category='测试小类')
        uni = University.objects.create(school_code='98001', name='换算测试高职学院',
                                        school_nature='PU', education_level='JC',
                                        governing_body='福建省', region='福建', city='福州市',
                                        region_type='1', city_type='1')
        for i, (year, total) in enumerate(sorted(_JC_PLAN_TOTALS.items()), start=1):
            code = AdmissionCode.objects.create(admission_year=year, exam_type='GK', university=uni,
                                                project_code='%04d' % (9800 + i),
                                                project_name='换算测试项目%d' % year)
            am = AdmissionMajorCode.objects.create(admission_code=code, candidate_type='WL',
                                                   major_code='980', major=major)
            AdmissionData.objects.create(admission_major=am, planned_enrollment=total,
                                         lowest_score='', highest_score='', average_score='',
                                         admission_rank='', tuition_fee='')

    def setUp(self):
        ScoreRankConverter.clear_cache()
        self.addCleanup(ScoreRankConverter.clear_cache)

    def test_basic(self):
        """判据 1：2025→2024，k=0.10850，±50 容差。
        Δ本科 119155−111573=7582 ＋ Δ专科 59360−47349=12011 ⇒ Δ=19593；T(2024)=180574
        ⇒ k=0.1085041；139772/(1+k)=126090.7 ⇒ 126091。"""
        self.assertEqual(ScoreRankConverter.convert_rank(139772, 'GK', 'WL', 2025, 2024), 126091)

    def test_multi_year_skipped(self):
        """判据 2：只做相邻年，跨两年返回 None 并计数。"""
        st = {}
        self.assertIsNone(ScoreRankConverter.convert_rank(1000, 'GK', 'WL', 2025, 2023, stats=st))
        self.assertEqual(st.get('skipped_multi_year'), 1)

    def test_same_year_passthrough(self):
        """判据 3：同年原样返回。"""
        self.assertEqual(ScoreRankConverter.convert_rank(1000, 'GK', 'WL', 2024, 2024), 1000)

    def test_ve_skipped(self):
        """判据 4：VE 无一分一段表 ⇒ None，不抛错。"""
        st = {}
        self.assertIsNone(ScoreRankConverter.convert_rank(1000, 'VE', 'GS', 2025, 2024, stats=st))
        self.assertEqual(st.get('skipped_non_gk'), 1)

    def test_no_batch_line_degrades(self):
        """判据 5：本科线标记缺失 ⇒ 降级为「仅专科计划增量」，返回非 None 且计数。

        🔴 库内只有 2021–2026 六年，且 §2.4 回填后 2023–2025 已全部标记
           ⇒ 本用例内临时置空 2022 年的 benke 标记（种子与生产库此处一致：2022 无标记），
              TestCase 事务回滚，不污染任何库。
        """
        ScoreRankTable.objects.filter(admission_year=2022, batch_line='BK').update(batch_line='NB')
        ScoreRankConverter.clear_cache()      # 标记变了 ⇒ 必须重读（_plan_cache 按年缓存本科线位次）
        st = {}
        out = ScoreRankConverter.convert_rank(1000, 'GK', 'WL', 2023, 2022, stats=st)
        self.assertIsNotNone(out)
        self.assertGreaterEqual(st.get('no_batch_line', 0), 1)