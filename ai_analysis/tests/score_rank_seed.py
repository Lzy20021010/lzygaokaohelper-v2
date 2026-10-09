"""
测试用一分一段表合成数据（M3-8 测试种子）。
仅用于验证换算内核连通性，非官方数据；真实表由 import_score_rank 导入 dev/test 库。
"""
from core_data.models import ScoreRankTable


def seed_score_rank_table(years=(2021, 2022, 2023, 2024, 2025), candidate_types=('WL', 'LS'), step=1):
    rows = []
    for year in years:
        for ct in candidate_types:
            for score in range(150, 751, 5):
                rows.append(ScoreRankTable(
                    province='福建', exam_type='GK', candidate_type=ct,
                    admission_year=year, score=score, count=250,
                    cumulative=int((750 - score) * 250) + 1000,
                    source='wps_kb', remark='test-seed',
                ))
    ScoreRankTable.objects.bulk_create(rows, ignore_conflicts=True)
    ScoreRankTable.objects.count()
    from ai_analysis.services.ScoreRankConverter import ScoreRankConverter
    ScoreRankConverter.clear_cache()
    return len(rows)
