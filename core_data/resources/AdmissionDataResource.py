from import_export import resources
from import_export.fields import Field
from core_data.models import AdmissionData, AdmissionMajorCode, AdmissionCode, University
from common.province import normalize_province
from core_data.resources.AdmissionCodeResource import PROVINCE_CODE_MAP, _resolve_batch
import logging

logger = logging.getLogger(__name__)

class AdmissionDataResource(resources.ModelResource):
    # 自定义字段，用于接收导入数据中的中文列名
    admission_year = Field(column_name='招生年份')
    exam_type = Field(column_name='考试类型')
    candidate_type = Field(column_name='考生类别')
    batch = Field(column_name='招生批次')
    project_code = Field(column_name='招生项目代码')
    major_code = Field(column_name='招生专业代码')
    planned_enrollment = Field(attribute='planned_enrollment', column_name='计划人数')
    highest_score = Field(attribute='highest_score', column_name='最高分')
    lowest_score = Field(attribute='lowest_score', column_name='最低分')
    average_score = Field(attribute='average_score', column_name='平均分')
    admission_rank = Field(attribute='admission_rank', column_name='投档位次')
    tuition_fee = Field(attribute='tuition_fee', column_name='收费标准')
    remarks = Field(attribute='remarks', column_name='备注')

    class Meta:
        model = AdmissionData
        fields = (
            'id',
            'admission_year',
            'exam_type',
            'candidate_type',
            'batch',
            'project_code',
            'major_code',
            'admission_major',
            'planned_enrollment',
            'highest_score',
            'lowest_score',
            'average_score',
            'admission_rank',
            'tuition_fee',
            'remarks'
        )
        import_order = fields
        exclude = []
        # exclude = ['id']
        import_id_fields = ['id']
        skip_unchanged = True  # 跳过未变化的字段
        report_skipped = True  # 报告跳过的行

    # 统一映射规则（仅保留考试类型的静态映射）
    FIELD_MAPPINGS = {
        '考试类型': {
            '普通高考': 'GK',
            '高职分类考试': 'VE',
        },
    }

    def before_import_row(self, row, **kwargs):
        """
        在每行数据导入前进行预处理：
        1. 根据 admission_year、exam_type、candidate_type、project_code、major_code 查找或创建 AdmissionMajorCode 实例。
        2. 将 exam_type 和 candidate_type 的显示名称转换为缩略名。
        3. 确保 admission_major 字段正确绑定。
        4. 转换 major_code 为指定格式的字符串。
        """
        # 获取相关字段的值
        admission_year = row.get('招生年份')
        exam_type_display = row.get('考试类型')
        candidate_type_display = row.get('考生类别')
        project_code = row.get('招生项目代码')
        major_code = row.get('招生专业代码')

        # 校验必要字段是否存在
        if not all([admission_year, exam_type_display, candidate_type_display, project_code, major_code]):
            logger.error("缺少必要的字段：招生年份、考试类型、考生类别、招生项目代码、招生专业代码")
            raise ValueError("缺少必要的字段：招生年份、考试类型、考生类别、招生项目代码、招生专业代码")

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
            logger.debug(f"查找或创建 AdmissionCode: 年份={admission_year}, 类型={row['考试类型']}, 项目代码={project_code}, 省={province}, 批={batch}")
            admission_code, created = AdmissionCode.objects.get_or_create(
                admission_year=admission_year,
                exam_type=row['考试类型'],  # 使用映射后的值
                university=university,
                project_code=project_code,
                province=province,
                batch=batch,
                defaults={'project_name': row.get('招生项目名称')}
            )
            logger.info(f"{'创建' if created else '找到'} AdmissionCode: ID={admission_code.id}")
        except Exception as e:
            logger.error(f"查找或创建 AdmissionCode 实例失败: {e}")
            raise ValueError(f"查找或创建 AdmissionCode 实例失败: {e}")

        try:
            # 获取 candidate_type 的缩略名
            temp_instance = AdmissionMajorCode()
            temp_instance.admission_code = admission_code  # 确保 admission_code 正确绑定
            candidate_type_choices = temp_instance.get_candidate_type_choices()
            display_to_short_map = {display: short for short, display in candidate_type_choices}

            # 检查 candidate_type 是否有效
            if candidate_type_display not in display_to_short_map:
                logger.error(f"无效的考生类别: {candidate_type_display}")
                raise ValueError(f"无效的考生类别: {candidate_type_display}，请检查数据是否正确")

            # 替换 candidate_type 为缩略名
            row['candidate_type'] = display_to_short_map[candidate_type_display]
            logger.debug(f"考生类别映射: {candidate_type_display} -> {row['candidate_type']}")

            # 查找或创建对应的 AdmissionMajorCode 实例
            logger.debug(f"查找或创建 AdmissionMajorCode: 代码={admission_code.id}, 类别={row['candidate_type']}, 专业代码={major_code}")
            batch_raw = (row.get('招生批次') or '').strip()
            batch = _resolve_batch(row, row.get('考试类型'), province) if batch_raw else ''
            filters = dict(admission_code=admission_code,
                           candidate_type=row['candidate_type'],
                           major_code=major_code)
            queryset = AdmissionMajorCode.objects.filter(**filters)
            if batch:
                queryset = queryset.filter(batch=batch)
            admission_major = queryset.first()
            if admission_major is None:
                hint = '' if batch else '（未提供招生批次，若同专业存在多批次请补该列）'
                raise ValueError(
                    '找不到对应的专业代码记录：%s／%s／%s %s'
                    % (admission_code.project_code, row['candidate_type'], major_code, hint))
            logger.info(f"命中 AdmissionMajorCode: ID={admission_major.id}")

            # 将 AdmissionMajorCode 实例绑定到 admission_major 字段
            row['admission_major'] = admission_major.id

            try:
                existing = AdmissionData.objects.get(admission_major=admission_major)
                row['id'] = existing.id  # 补充 id 字段
                logger.debug(f"找到现有 AdmissionData: ID={existing.id}")
            except AdmissionData.DoesNotExist:
                row['id'] = None  # 新建时留空
                logger.debug("未找到现有 AdmissionData，将创建新记录")
        except Exception as e:
            logger.error(f"查找或创建 AdmissionMajorCode 实例失败: {e}")
            print(row)
            raise ValueError(f"查找或创建 AdmissionMajorCode 实例失败: {e}")

        # 处理专业代码字段：数字转字符串并补零
        self._format_major_code(row)
        
        # 删除不需要导入的字段
        del row['招生年份']
        del row['考试类型']
        del row['考生类别']
        del row['招生项目代码']
        del row['招生专业代码']
        row.pop('招生院校', None)
        row.pop('招生省份', None)
        row.pop('招生批次', None)
        row.pop('专业组代号', None)
        row.pop('再选科目', None)
        row.pop('专业组备注', None)
    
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
            exam_type_display = row.get('考试类型')
            
            # 如果已经映射过，使用映射后的值
            if exam_type_display in ['GK', 'VE']:
                exam_type = exam_type_display
            else:
                # 使用显示名称映射
                exam_type = self.FIELD_MAPPINGS.get('考试类型', {}).get(exam_type_display, exam_type_display)
            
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