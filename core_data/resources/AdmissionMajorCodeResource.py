from import_export import resources
from import_export.fields import Field
from import_export.widgets import ForeignKeyWidget
from core_data.models import (AdmissionMajorCode, AdmissionCode, AdmissionMajorGroup,
                              MajorCatalog, University)
from common.province import normalize_province
from core_data.resources.AdmissionCodeResource import PROVINCE_CODE_MAP, _resolve_batch
import logging

logger = logging.getLogger(__name__)

class SafeForeignKeyWidget(ForeignKeyWidget):
    def clean(self, value, row=None, **kwargs):
        try:
            return super().clean(value, row, **kwargs)
        except self.model.DoesNotExist:
            logger.warning(f"未找到匹配的专业名称: {value}")
            return None
        except Exception as e:
            logger.error(f"处理专业名称时发生未知错误: {e}")
            return None

class AdmissionMajorCodeResource(resources.ModelResource):
    # 自定义字段，用于接收导入数据中的中文列名
    admission_year = Field(column_name='招生年份')
    exam_type = Field(column_name='考试类型')
    project_code = Field(column_name='招生项目代码')
    project_name = Field(column_name='招生项目名称')
    group_code = Field(column_name='专业组代号')
    major_code = Field(attribute='major_code', column_name='招生专业代码')
    major = Field(attribute='major', column_name='招生专业名称', widget=SafeForeignKeyWidget(MajorCatalog, 'major_name'))
    major_direction = Field(attribute='major_direction', column_name='招生专业方向')
    target_region = Field(attribute='target_region',column_name='面向（定向）地区')

    class Meta:
        model = AdmissionMajorCode
        fields = (
            'province',
            'admission_year',
            'exam_type',
            'candidate_type',
            'batch',
            'project_code',
            'project_name',
            'admission_code',
            'group_code',
            'major_code',
            'major',
            'major_direction',
            'target_region'
        )
        import_order = fields
        exclude = ['id']
        import_id_fields = ['admission_code', 'batch', 'candidate_type', 'major_code']

    # 统一映射规则
    FIELD_MAPPINGS = {
        '考试类型': {
            '普通高考': 'GK',
            '高职分类考试': 'VE',
        }
    }

    def before_import_row(self, row, **kwargs):
        """
        在每行数据导入前进行预处理：
        1. 利用自定义字段（招生年份、考试类型、招生项目代码、招生项目名称）查找或创建 AdmissionCode 实例。
        2. 根据 FIELD_MAPPINGS 映射字段值。
        3. 将考生类别的显示名称转换为缩略名。
        4. 转换 major_code 为指定格式的字符串。
        """
        # 获取相关字段的值
        admission_year = row.get('招生年份')
        exam_type = row.get('考试类型')
        project_code = row.get('招生项目代码')
        project_name = row.get('招生项目名称')
        candidate_type_display = row.get('考生类别')
        major_name = row.get('招生专业名称')

        # 校验必要字段是否存在
        if not all([admission_year, exam_type, project_code, project_name]):
            logger.error("缺少必要的字段：招生年份、考试类型、招生项目代码、招生项目名称")
            raise ValueError("缺少必要的字段：招生年份、考试类型、招生项目代码、招生项目名称")

        # 字段映射：将“考试类型”转换为缩略名
        for field_name, mapping in self.FIELD_MAPPINGS.items():
            if field_name in row:
                old_value = row[field_name]
                new_value = mapping.get(row[field_name], row[field_name])
                if old_value != new_value:
                    logger.debug(f"字段映射: {field_name} '{old_value}' -> '{new_value}'")
                row[field_name] = new_value

        try:
            # 查找或创建对应的 AdmissionCode 实例（先按院校名显式定位，避免 default='1' 静默挂错）
            university_name = row.get('招生院校')
            if not university_name:
                raise ValueError("缺少招生院校列：导入 CSV 必须提供「招生院校」")
            university = University.objects.filter(name=university_name).first()
            if university is None:
                raise ValueError(f"院校不存在，请先在院校库维护：{university_name}")
            province_raw = (row.get('招生省份') or '').strip()
            province = normalize_province(PROVINCE_CODE_MAP.get(province_raw, province_raw)) or 'FJ'
            batch = _resolve_batch(row, row.get('考试类型'), province)
            row['招生批次'] = batch
            admission_code = (
                AdmissionCode.objects
                .filter(admission_year=admission_year, exam_type=row['考试类型'],
                        university=university, project_code=project_code, province=province)
                .filter(batch__regex=r'(^|,)%s(,|$)' % batch)
                .first()
            )
            if admission_code is None:
                raise ValueError(
                    '找不到对应的招生项目：%s／%s／%s／%s 不含批次 %s，请先在招生院校（项目）代码库维护'
                    % (admission_year, row['考试类型'], project_code, province, batch))
            logger.info(f"命中 AdmissionCode: ID={admission_code.id}（批次 {batch}）")
        except Exception as e:
            logger.error(f"查找或创建 AdmissionCode 实例失败: {e}")
            raise ValueError(f"查找或创建 AdmissionCode 实例失败: {e}")

        # 将 AdmissionCode 实例绑定到 admission_code 字段
        row['admission_code'] = admission_code.id
        
        # 处理考生类别字段
        if candidate_type_display:
            # 显式创建 AdmissionCode 实例并赋值给临时对象
            temp_instance = AdmissionMajorCode()
            temp_instance.admission_code = admission_code  # 确保 admission_code 正确绑定
            candidate_type_choices = temp_instance.get_candidate_type_choices()
            # 构建从显示名称到缩略名的映射字典
            display_to_short_map = {display: short for short, display in candidate_type_choices}
            # 进行映射转换
            if candidate_type_display in display_to_short_map:
                row['candidate_type'] = display_to_short_map[candidate_type_display]
                logger.debug(f"考生类别映射: {candidate_type_display} -> {row['candidate_type']}")
            else:
                logger.error(f"无效的考生类别: {candidate_type_display}")
                raise ValueError(f"无效的考生类别: {candidate_type_display}，请检查数据是否正确")
        else:
            logger.error("考生类别不能为空")
            raise ValueError("考生类别不能为空，请提供有效的考生类别")

        # 处理专业代码字段：数字转字符串并补零
        # 专业组代号：本科批必填且必须能匹配到专业组；非本科批必须留空
        raw_group_code = str(row.get('专业组代号') or '').strip()
        if batch == 'BK':
            if not raw_group_code:
                raise ValueError('本科批专业代码必须填写专业组代号')
            if not raw_group_code.isdigit():
                raise ValueError('专业组代号必须为数字')
            width = 3 if province == 'FJ' else (2 if province == 'JS' else None)
            if width is None:
                raise ValueError('未知招生省份，无法确定专业组代号位数')
            if len(raw_group_code) > width:
                raise ValueError('专业组代号超出位数：%s 省要求 %d 位' % (province, width))
            row['专业组代号'] = raw_group_code.zfill(width)
            group = AdmissionMajorGroup.objects.filter(
                admission_code_id=admission_code.id,
                candidate_type=row['candidate_type'],
                group_code=row['专业组代号'],
            ).first()
            if group is None:
                raise ValueError(
                    '找不到对应的专业组：项目 %s／考生类别 %s／专业组代号 %s，请先在专业组库维护'
                    % (admission_code.project_code, row['candidate_type'], row['专业组代号']))
            row['major_group'] = group.id
        else:
            if raw_group_code:
                raise ValueError('只有本科批可以填写专业组代号')
            row['major_group'] = None

        self._format_major_code(row)
        
        # 处理专业名称字段：只在本批次的目录集合内匹配（口径⑥⑨），禁跨目录兜底
        try:
            if major_name:
                levels = ('OG', 'VG') if batch == 'BK' else ('JC',)
                rows = list(MajorCatalog.objects
                            .filter(major_name=major_name, education_level__in=levels)
                            .values('major_code', 'education_level'))
                if batch == 'BK':
                    rank = {lv: i for i, lv in enumerate(levels)}
                    rows.sort(key=lambda r: rank.get(r['education_level'], 99))
                    major = MajorCatalog.objects.filter(major_code=rows[0]['major_code']).first() if rows else None
                else:
                    major = (MajorCatalog.objects.filter(major_code=rows[0]['major_code']).first()
                             if len(rows) == 1 else None)
                row['major'] = major.id if major else None
                if major:
                    logger.debug(f"专业名称映射: {major_name} -> ID={major.id}（批次 {batch}）")
                else:
                    logger.warning(
                        f"专业名称在本批次目录内未唯一匹配或不存在: {major_name}（批次 {batch}，候选 {len(rows)} 条）")
            else:
                row['major'] = None  # 招生专业名称为空时也允许为空
                logger.debug("专业名称为空，设置为None")
        except Exception as e:
            logger.error(f"处理专业名称时发生未知错误: {e}")
            row['major'] = None

        # 招生省份只用于定位招生项目，本模型无该字段
        row.pop('招生省份', None)
        return row

    def after_import_row(self, row, row_result, **kwargs):
        instance = row_result.instance
        if instance and hasattr(instance, 'candidate_type'):
            instance.candidate_type = row.get('candidate_type')
            instance.save(update_fields=['candidate_type'])
            logger.info(f"更新考生类别: ID={instance.id}, 类别={instance.candidate_type}")

    def _format_major_code(self, row):
        """
        格式化专业代码：
        - 高职分类考试（VE）：转换为 2 位数字，不足补零（如 5 → '05'）
        - 普通高考（GK）：转换为 3 位数字，不足补零（如 25 → '025'）
        
        Args:
            row: 导入数据行
        """
        major_code_value = row.get('招生专业代码')
        
        if major_code_value is None or major_code_value == '':
            return
        
        # 尝试转换为整数（处理数字格式）
        try:
            if isinstance(major_code_value, (int, float)):
                major_code_num = int(float(major_code_value))
            elif isinstance(major_code_value, str):
                # 去除空格和特殊字符
                major_code_value = major_code_value.strip()
                # 尝试转换为数字
                major_code_num = int(float(major_code_value))
            else:
                logger.warning(f"无法转换的专业代码：{major_code_value}")
                return
            
            # 获取考试类型
            exam_type = row.get('考试类型')
            
            # 根据考试类型格式化
            if exam_type == 'VE':
                # 高职分类：2 位数字
                formatted_code = f'{major_code_num:02d}'
            elif exam_type == 'GK':
                # 普通高考：3 位数字
                formatted_code = f'{major_code_num:03d}'
            else:
                # 未知考试类型，保持原样
                formatted_code = str(major_code_num)
            
            # 更新 row 中的值
            old_value = row.get('招生专业代码')
            row['招生专业代码'] = formatted_code
            if old_value != formatted_code:
                logger.debug(f"专业代码格式化: {old_value} -> {formatted_code}")
            
        except (ValueError, TypeError) as e:
            logger.warning(f"专业代码格式转换失败：{major_code_value}, 错误：{e}")
            # 保持原值
            pass