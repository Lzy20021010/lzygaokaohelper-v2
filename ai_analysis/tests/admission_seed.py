"""
测试用招生数据图合成种子（ENV-T3）。

背景：Django 测试库只按迁移建表，不复制业务数据，本仓测试库三张招生表
（admissioncode / admissionmajorcode / admissiondata）恒为 0 行，导致
录取预测与方案生成的用例要么 setUpClass 抛错、要么拿不到候选。

本模块在测试内自造一份最小数据图（1 院校 × 1 专业 × N 年），
为合成数据，非真实业务数据。

数据图形态（exam_type / candidate_type / 招生专业代码位数由参数决定）：
    University ×1 + MajorCatalog ×1
     └ AdmissionCode(2023/2024/2025, GK 或 VE)
        └ AdmissionMajorCode(WL 001 / GS 01)
           └ AdmissionData(lowest_score ...)

必须每年各建一条 AdmissionCode：预测内核按 admission_year__lt 回溯历年，
若全部挂在同一条招生代码上，档位会全为 None。
"""
from core_data.models import (
    AdmissionCode,
    AdmissionData,
    AdmissionMajorCode,
    MajorCatalog,
    University,
)

SCHOOL_CODE = '99999'
PROJECT_CODE = '9999'
MAJOR_CATALOG_CODE = '080901'
ADMISSION_MAJOR_CODE = '001'


def _get_or_create_university():
    """取或建合成院校。school_code 无唯一约束，故用 filter().first() 而非 get_or_create。"""
    university = University.objects.filter(school_code=SCHOOL_CODE).first()
    if university is not None:
        return university
    return University.objects.create(
        school_code=SCHOOL_CODE,
        name='测试大学（合成数据）',
        governing_body='福建省教育厅',
        region='福建',
        city='福州',
    )


def _get_or_create_major():
    """取或建合成专业。major_code 无唯一约束，故用 filter().first()。"""
    major = MajorCatalog.objects.filter(major_code=MAJOR_CATALOG_CODE).first()
    if major is not None:
        return major
    return MajorCatalog.objects.create(
        major_code=MAJOR_CATALOG_CODE,
        major_name='测试专业（合成数据）',
        major_category='测试大类',
        sub_category='测试小类',
    )


def seed_admission_graph(years=(2023, 2024, 2025),
                         lowest_by_year=None,
                         candidate_type='WL',
                         exam_type='GK',
                         admission_major_code=ADMISSION_MAJOR_CODE):
    """构造最小招生数据图，返回 {年份: AdmissionMajorCode}。幂等，可重复调用。

    exam_type='GK' 时招生专业代码须 3 位；exam_type='VE' 时须 2 位，故用参数区分。
    """
    lowest_by_year = lowest_by_year or {2023: '545', 2024: '550', 2025: '552'}

    university = _get_or_create_university()
    major = _get_or_create_major()

    graph = {}
    for year in years:
        admission_code = AdmissionCode.objects.filter(
            admission_year=year,
            exam_type=exam_type,
            university=university,
            project_code=PROJECT_CODE,
        ).first()
        if admission_code is None:
            admission_code = AdmissionCode.objects.create(
                admission_year=year,
                exam_type=exam_type,
                university=university,
                project_code=PROJECT_CODE,
                project_name=university.name,
            )

        admission_major = AdmissionMajorCode.objects.filter(
            admission_code=admission_code,
            candidate_type=candidate_type,
            major_code=admission_major_code,
        ).first()
        if admission_major is None:
            admission_major = AdmissionMajorCode.objects.create(
                admission_code=admission_code,
                candidate_type=candidate_type,
                major_code=admission_major_code,
                major=major,
            )

        if AdmissionData.objects.filter(admission_major=admission_major).first() is None:
            lowest = lowest_by_year.get(year)
            AdmissionData.objects.create(
                admission_major=admission_major,
                planned_enrollment='50',
                tuition_fee='5000',
                lowest_score=lowest,
                highest_score=str(int(lowest) + 30) if lowest else None,
                average_score=str(int(lowest) + 10) if lowest else None,
                admission_rank='45000',
                remarks='test-seed',
            )

        graph[year] = admission_major

    return graph
