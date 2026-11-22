"""省份常量：数据库统一存两位缩写（FJ／福建、JS／江苏），中文只用于展示。

🔴 Lzy 2026-11-16 21:4x 与 21:48 两次裁定：
   · 产品省份、考生 `Student.exam_province` **一律存缩略名**；
   · **不做双向映射** —— 库里不并存中文，业务代码不接受中文入参；
   · 只有与院校地区库（`University.region`，值仍是中文）对接时才单向转中文，
     转换点集中在 `province_label()`，禁止各处自行用中文比较。

后续 PRE 系列（本科批、多省扩展）新增的省份字段同样 import 本模块。
"""

PROVINCE_CHOICES = (
    ('FJ', '福建'),
    ('JS', '江苏'),
)
PROVINCE_LABEL = dict(PROVINCE_CHOICES)
PROVINCE_CODES = [code for code, _ in PROVINCE_CHOICES]


def normalize_province(value):
    """'fj'／' FJ ' → 'FJ'；空值、非字符串或不在闭集返回 None（**不认中文**）。"""
    if not isinstance(value, str):
        return None
    code = value.strip().upper()
    return code if code in PROVINCE_CODES else None


def province_label(value):
    """'FJ' → '福建'；用于与院校地区库比对／展示。无法识别返回 ''。"""
    return PROVINCE_LABEL.get(normalize_province(value) or '', '')


# 江苏口径（Lzy 2026-11-22 裁定）：对**全部模型与全部 Admin** 一律生效。
JIANGSU_CODE = 'JS'
JIANGSU_FORBIDDEN_EXAM_TYPE = 'VE'
JIANGSU_FORBIDDEN_BATCH = 'ZT'
MSG_JS_NO_EXAM_TYPE = '江苏省不设置高职分类考试'
MSG_JS_NO_BATCH = '江苏省不设置专科提前批'


def jiangsu_violation(province, exam_type=None, batch_codes=None):
    """返回违反江苏口径的中文提示；无违反返回 ''。

    province 只认两位缩略名（模型字段都存缩略名，天然满足）；
    无法识别按「非江苏」处理。exam_type 为空、batch_codes 为空序列时跳过对应判断。
    """
    if (province or '').strip().upper() != JIANGSU_CODE:
        return ''
    if (exam_type or '').strip().upper() == JIANGSU_FORBIDDEN_EXAM_TYPE:
        return MSG_JS_NO_EXAM_TYPE
    if batch_codes and JIANGSU_FORBIDDEN_BATCH in tuple(batch_codes):
        return MSG_JS_NO_BATCH
    return ''
