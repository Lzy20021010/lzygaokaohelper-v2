import logging
import re

from django.db.models import Q
from core_data.models import AdmissionCode, AdmissionData, AdmissionMajorCode
from rest_framework import serializers
from ..models import Plan

logger = logging.getLogger(__name__)

class PlanSerializer(serializers.ModelSerializer):
    """
    志愿方案序列化器
    
    功能：
    1. 基础字段序列化
    2. AI 生成方案的智能解析（提取摘要信息）
    3. 方案类型和考生信息的展示
    """
    # 只读字段：从模型方法或关联对象获取
    type_display = serializers.CharField(source='get_type_display', read_only=True)
    student_name = serializers.CharField(source='student.name', read_only=True)
    
    # AI 方案解析字段（动态提取 content 中的关键信息）
    optimal_plan_summary = serializers.SerializerMethodField(
        help_text="最优方案摘要（前 5 个志愿）"
    )
    gradient_distribution = serializers.SerializerMethodField(
        help_text="梯度分布统计"
    )
    total_slots = serializers.IntegerField(
        source='content.total_slots',
        read_only=True,
        help_text="总志愿数"
    )
    generated_at = serializers.DateTimeField(
        source='content.generated_at',
        read_only=True,
        allow_null=True,
        help_text="生成时间"
    )

    # 提取最优方案的前5个志愿
    def get_optimal_plan_summary(self, obj):
        if isinstance(obj.content, dict) and 'optimal_plan' in obj.content:
            optimal_plan = obj.content['optimal_plan']
            # 返回前5个志愿的简化信息
            return [
                {
                    'volunteer_index': v.get('volunteer_index'),
                    'university_name': v.get('university_name'),
                    'major_name': v.get('major_name'),
                    'gradient_label': v.get('gradient_label'),
                }
                for v in optimal_plan[:5]
            ]
        return None

    # 提取梯度分布统计
    def get_gradient_distribution(self, obj):
        if isinstance(obj.content, dict) and 'gradient_distribution' in obj.content:
            return obj.content['gradient_distribution']
        return None

    # 创建方案时自动关联学生
    def create(self, validated_data):
        # 从 context 获取 student（如果 perform_create 没有设置）
        if 'student' not in validated_data:
            student_id = self.context.get('student_id')
            if student_id:
                from ..models import Student
                validated_data['student'] = Student.objects.get(pk=student_id)
        return super().create(validated_data)
    
    class Meta:
        model = Plan
        fields = [
            # 基础字段
            'id',
            'student',
            'student_name',
            'name',
            'type',
            'type_display',
            'content',
            'is_final',
            'last_exported_at',
            'created_at',
            'updated_at',
            
            # AI 方案特有字段
            'optimal_plan_summary',
            'gradient_distribution',
            'total_slots',
            'generated_at',
        ]
        read_only_fields = [
            'id',
            'student',
            'created_at',
            'updated_at',
            'type_display',
            'student_name',
            'optimal_plan_summary',
            'gradient_distribution',
            'total_slots',
            'generated_at',
            'last_exported_at',
        ]


def _project_suffix(project_name) -> str:
    """W-11：取 project_name 末尾括号内的内容；无括号返回空串（普通类）。唯一实现，禁止另写一份。"""
    if not project_name:
        return ''
    s = str(project_name).strip()
    for lb, rb in (('（', '）'), ('(', ')')):
        if s.endswith(rb):
            i = s.rfind(lb)
            if i > 0:
                return s[i + 1:-1].strip()
    return ''



_REGION_BRACKET_RE = re.compile(r'[（(].*?[)）]')


def _norm_region(value):
    """W-12：地市/定向地区归一化，用于跨年匹配键（不入库、不改数据）。

    规则：
      1. None / 空串 -> None
      2. 取换行前首行（兼容 '福州\n（不含平潭）' 存储形态）
      3. 去掉中英文括号及其内容：'福州（不含平潭）' -> '福州'
      4. strip；结果为空串 -> None
    严禁模糊匹配、严禁把 '泉州台商投资区' 归并成 '泉州'（不同招生单元，宁可不匹配）。
    """
    if not value:
        return None
    text = str(value).split('\n')[0]
    text = _REGION_BRACKET_RE.sub('', text).strip()
    return text or None


class PlanDetailSerializer(PlanSerializer):
    """
    方案详情序列化器（W-8）

    在 PlanSerializer 基础上新增只读字段 admission_detail：
    按考生 admission_year 回查录取数据，供前端展示院校代码/专业代码/分数/位次。

    设计约束：
    - 只读，不写库；content 保持原始快照不被污染
    - 批量查询，禁止 N+1（W-11：AdmissionCode/AdmissionMajorCode/AdmissionData 共 3 次，与志愿条数无关）
    - 数据缺失一律返回 None，禁止补 0 或用其它年份冒充

    W-11 跨年匹配口径（修复 W-8-OC-2 / W-11-OC-2 错配）：
    - 当年（Y）键不变：project_code + major_code + candidate_type
    - 前一年（Y-1）键：university_id + 项目后缀 + 专业名 + candidate_type + 地市（W-12）；
      project_code 跨年被回收复用、major_code 为院校内流水号会整段重排，均禁止跨年使用
    - 同键多命中先用 major_code 消歧（恰 1 条才采用），否则弃权 None；严禁取第一条/挑最高分
    - 项目后缀不入库：读取时由当年命中的 AdmissionCode.project_name 现解析（_project_suffix）
    - 院校名展示一律取 University.name（当前名）；更名就地更新，university_id 跨年稳定
    """

    admission_detail = serializers.SerializerMethodField(
        help_text="志愿录取数据明细（按考生年份回查，只读）"
    )

    class Meta(PlanSerializer.Meta):
        fields = PlanSerializer.Meta.fields + ['admission_detail']
        read_only_fields = PlanSerializer.Meta.read_only_fields + ['admission_detail']

    @staticmethod
    def _parse_keys(item):
        """解析单条志愿的匹配键（容错，不抛异常）：返回 (招生代号 pc, 拆出的专业码 mc, 考生类别 ct)"""
        pc = str(item.get('admission_code') or '').strip()      # 4 位招生院校（项目）代号
        full = str(item.get('major_code') or '').strip()        # 拼接码，如 8448001
        ct = item.get('candidate_type')
        mc = ''
        if full:
            mc = full[len(pc):] if pc and full.startswith(pc) else full
        return (pc or None, mc or None, ct)

    @staticmethod
    def _ad_dict(ad, year, region=None):
        """AdmissionData → 展示字典；分数/位次为 CharField 原值字符串，禁止数值转换"""
        if ad is None:
            return None
        return {
            'year': year,
            'target_region': region,      # W-12：原始值（非归一化），供前端标注地市
            'planned_enrollment': ad.planned_enrollment,
            'highest_score': ad.highest_score,
            'lowest_score': ad.lowest_score,
            'average_score': ad.average_score,
            'admission_rank': ad.admission_rank,
            'tuition_fee': ad.tuition_fee,
            'remarks': ad.remarks,
        }

    def get_admission_detail(self, obj):
        items = (obj.content or {}).get('optimal_plan') or []
        if not items:
            return []

        student = obj.student
        Y = getattr(student, 'admission_year', None)

        logger.debug("开始组装方案录取数据明细", extra={
            'plan_id': obj.id, 'year': Y, 'items': len(items),
        })

        # 1) 逐条解析匹配键（沿用 _parse_keys；保持与 optimal_plan 等长、同序）
        parsed = [self._parse_keys(it) if isinstance(it, dict) else (None, None, None) for it in items]

        # 2) 三次批量查询（W-11，无 N+1；第 3 次单独查 AdmissionData，
        #    不用反向 JOIN，否则「有码无数据」行取不到专业名/后缀）
        cur_index = {}     # Y 年：{(project_code, major_code, candidate_type): AdmissionMajorCode}
        prev_index = {}    # Y-1 年：{(university_id, suffix, major_name, candidate_type, region): [AdmissionMajorCode]}
        data_by_amid = {}  # {admission_major_id: AdmissionData}
        prev_dup = 0
        if Y:
            pcs = sorted({pc for pc, _, _ in parsed if pc})
            if pcs:
                # 查询①：Y 年项目映射（(年,考试类型,project_code) 全库唯一）；
                # project_name 用于当年命中后现解析后缀（不入库）
                pc2uid = {}
                for row in (AdmissionCode.objects
                            .filter(admission_year=Y, project_code__in=pcs)
                            .values('project_code', 'university_id', 'project_name')):
                    pc2uid[row['project_code']] = row['university_id']

                uids = sorted({uid for uid in pc2uid.values() if uid})

                # 查询②：两年专业码（AdmissionMajorCode 为主表，select_related 携带院校与专业名）
                majors = (AdmissionMajorCode.objects
                          .filter(
                              Q(admission_code__admission_year=Y,
                                admission_code__project_code__in=pcs) |
                              Q(admission_code__admission_year=Y - 1,
                                admission_code__university_id__in=uids)
                          )
                          .select_related('admission_code', 'admission_code__university', 'major'))
                amids = []
                for m in majors:
                    ac = m.admission_code
                    if ac.admission_year == Y:
                        cur_index[(ac.project_code, m.major_code, m.candidate_type)] = m
                    else:
                        # Y-1 年按新键建索引；major 外键为空（无专业名可匹配，全库仅 0.9%）一律不入索、弃权
                        mname = m.major.major_name if m.major else None
                        if mname:
                            key = (
                                ac.university_id,
                                _project_suffix(ac.project_name),
                                mname,
                                m.candidate_type,
                                _norm_region(m.target_region),   # ← W-12：地市级招生单元
                            )
                            prev_index.setdefault(key, []).append(m)
                    amids.append(m.id)

                # 查询③：录取数据
                for ad in AdmissionData.objects.filter(admission_major_id__in=amids).order_by('id'):
                    if ad.admission_major_id in data_by_amid:
                        # 同一专业代码多条招生数据：取第一条并留痕（理论上不应出现）
                        logger.warning("同一专业代码存在多条招生数据，取第一条", extra={
                            'plan_id': obj.id, 'admission_major_id': ad.admission_major_id,
                        })
                        continue
                    data_by_amid[ad.admission_major_id] = ad

        # 3) 组装（缺失一律 None；matched=False 亦返回同结构；键集合与 W-8 一致）
        result = []
        matched_count = 0
        previous_available = 0
        for it, (pc, mc, ct) in zip(items, parsed):
            vi = it.get('volunteer_index') if isinstance(it, dict) else None
            entry = {
                'volunteer_index': vi,
                'matched': False,
                'major_code_only': mc,
                'admission_code': pc,
                'admission_year': Y,
                'prev_year': (Y - 1) if Y else None,
                'exam_type': None,
                'project_name': None,
                'candidate_type': ct,
                'target_region': None,
                'major_direction': None,
                'university': None,
                'current': None,
                'previous': None,
            }
            cur = cur_index.get((pc, mc, ct)) if (pc and mc and ct) else None
            if cur is not None:
                # 当年命中：current 与展示信息一律来自 Y 年记录（project_code 键不变）
                ac = cur.admission_code
                entry['matched'] = True
                matched_count += 1
                entry['exam_type'] = ac.exam_type
                entry['project_name'] = ac.project_name
                entry['target_region'] = cur.target_region
                entry['major_direction'] = cur.major_direction
                u = ac.university
                if u is not None:
                    entry['university'] = {
                        'school_code': u.school_code,
                        'name': u.name,
                        'region': u.region,
                        'city': u.city,
                        'city_type': u.city_type,
                        'education_level': u.education_level,
                        'school_nature': u.school_nature,
                        'governing_body': u.governing_body,
                    }
                cur_ad = data_by_amid.get(cur.id)
                if cur_ad is not None:
                    entry['current'] = self._ad_dict(cur_ad, Y, cur.target_region)

                # 前一年（Y-1）：university_id + 项目后缀 + 专业名 + candidate_type + 地市（W-12）；
                # 严禁用 project_code / 仅用 major_code 跨年兜底；cur_region 无匹配即弃权（严禁跨地市兜底）
                sfx = _project_suffix(ac.project_name)
                mname = cur.major.major_name if cur.major else (
                    it.get('major_name') if isinstance(it, dict) else None)
                if mname:
                    cur_region = _norm_region(cur.target_region)      # 当年地市，取 Y 年命中行
                    cands = prev_index.get((ac.university_id, sfx, mname, ct, cur_region)) or []
                    prev_row = None
                    if len(cands) == 1:
                        prev_row = cands[0]
                    elif len(cands) >= 2:
                        # 同名多码：先用 major_code 精确消歧；仍非唯一 → 弃权 null，严禁取第一条
                        prev_dup += 1
                        exact = [r for r in cands if r.major_code == mc]
                        if len(exact) == 1:
                            prev_row = exact[0]
                        else:
                            logger.warning('跨年同键多命中且无法用专业码消歧，弃权', extra={
                                'plan_id': obj.id, 'university_id': ac.university_id,
                                'suffix': sfx, 'major_name': mname,
                                'candidate_type': ct, 'count': len(cands),
                                'cur_region': cur_region,
                            })
                    if prev_row is not None:
                        prev_ad = data_by_amid.get(prev_row.id)
                        if prev_ad is not None:
                            entry['previous'] = self._ad_dict(prev_ad, Y - 1, prev_row.target_region)
                            previous_available += 1
            result.append(entry)

        logger.info("方案录取数据明细组装完成", extra={
            'plan_id': obj.id,
            'matched': matched_count,
            'previous_available': previous_available,
            'prev_dup': prev_dup,
        })
        return result
