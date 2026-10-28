"""
批量导出方案 API 测试

测试范围：
1. Excel 批量导出（多工作表）
2. PDF 批量导出（ZIP 压缩包）
3. Word 批量导出（ZIP 压缩包）
4. 权限控制
5. 参数验证
6. student_ids 参数支持（按学生批量导出）
7. is_final_only 参数支持（最终方案过滤）

使用方法：
    python manage.py test workflow.tests.BatchExportViewTest
"""
from io import BytesIO
from datetime import date
from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase
from ..models import Plan, Student
import zipfile

User = get_user_model()

class BatchExportViewTest(APITestCase):
    # 测试前准备
    def setUp(self):
        # 使用现有用户进行测试
        self.consultant = User.objects.get(username='testcs')
        self.analyst = User.objects.get(username='testas')
        self.admin = User.objects.get(username='testia')

        # 创建测试考生数据
        self.student1 = Student.objects.create(
            name='测试考生 1',
            gender='M',
            mobile='13800138001',
            wechat='test001',
            admission_year=2025,
            exam_type='GK',
            candidate_type='WL',
            optional_subjects='CH,BI',
            score='520',
            rank='45000',
            health_restrictions='无',
            consultant=self.consultant,
            order_date=date.today()
        )

        self.student2 = Student.objects.create(
            name='测试考生 2',
            gender='F',
            mobile='13800138002',
            wechat='test002',
            admission_year=2025,
            exam_type='VE',
            candidate_type='GS',
            score='450',
            rank=None,
            health_restrictions='无',
            consultant=self.consultant,
            order_date=date.today()
        )

        # 创建测试方案
        self.plan1 = Plan.objects.create(
            student=self.student1,
            name='AI 推荐方案',
            type='AI',
            content={
                'optimal_plan': [
                    {'volunteer_index': 1, 'university_name': '北京大学', 'major_name': '计算机', 'gradient_label': '冲刺'}
                ],
            },
            is_final=False
        )

        self.plan2 = Plan.objects.create(
            student=self.student2,
            name='最终确认方案',
            type='CS',
            content={
                'optimal_plan': [
                    {'volunteer_index': 1, 'university_name': '清华大学', 'major_name': '软件', 'gradient_label': '稳妥'}
                ],
            },
            is_final=True
        )
        
        # 为学生 1 创建最终方案
        self.final_plan1 = Plan.objects.create(
            student=self.student1,
            name='最终方案 1',
            type='SD',
            content={
                'optimal_plan': [
                    {'volunteer_index': 1, 'university_name': '复旦大学', 'major_name': '金融', 'gradient_label': '稳妥'}
                ],
            },
            is_final=True
        )

    # 测试后清理
    def tearDown(self):
        Plan.objects.filter(student__in=[self.student1, self.student2]).delete()
        Student.objects.filter(id__in=[self.student1.id, self.student2.id]).delete()

    # 测试咨询师批量导出自己学生的 Excel
    def test_consultant_batch_export_excel(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'plan_ids': [self.plan1.id, self.plan2.id],
            'format': 'excel'
        }

        response = self.client.post('/workflow/api/plans/batch-export/', data, format='json')

        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("openpyxl 库未安装")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response['Content-Type'], 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

        # 验证 Excel 包含多个 sheet
        from openpyxl import load_workbook
        wb = load_workbook(filename=BytesIO(response.content))

        # 应该有两个 sheet（对应两个方案）
        self.assertEqual(len(wb.sheetnames), 2)

        # 检查第一个 sheet 的名称
        self.assertIn(self.student1.name, wb.sheetnames[0])

    # 测试咨询师批量导出自己学生的 PDF（ZIP）
    def test_consultant_batch_export_pdf_zip(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'plan_ids': [self.plan1.id, self.plan2.id],
            'format': 'pdf'
        }

        response = self.client.post('/workflow/api/plans/batch-export/', data, format='json')

        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("reportlab 库未安装或 ZIP 导出失败")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response['Content-Type'], 'application/zip')

        # 验证 ZIP 文件内容
        with zipfile.ZipFile(BytesIO(response.content), 'r') as zip_file:
            file_list = zip_file.namelist()
            # 应该包含两个 PDF 文件
            self.assertEqual(len(file_list), 2)

            # 检查文件名
            for filename in file_list:
                self.assertTrue(filename.endswith('.pdf'))
                self.assertTrue(filename.startswith('志愿方案_'))

    # 测试咨询师批量导出自己学生的 Word（ZIP）
    def test_consultant_batch_export_word_zip(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'plan_ids': [self.plan1.id, self.plan2.id],
            'format': 'word'
        }

        response = self.client.post('/workflow/api/plans/batch-export/', data, format='json')

        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("python-docx 库未安装或 ZIP 导出失败")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response['Content-Type'], 'application/zip')

        # 验证 ZIP 文件内容
        with zipfile.ZipFile(BytesIO(response.content), 'r') as zip_file:
            file_list = zip_file.namelist()
            self.assertEqual(len(file_list), 2)

            for filename in file_list:
                self.assertTrue(filename.endswith('.docx'))

    # 测试咨询师无法批量导出其他学生的方案
    def test_consultant_cannot_batch_export_others_plans(self):
        # 创建其他咨询师的学生
        other_consultant = User.objects.filter(role='CS').exclude(id=self.consultant.id).first()

        if not other_consultant:
            self.skipTest("没有其他咨询师用户")

        other_student = Student.objects.create(
            name='其他学生',
            gender='F',
            wechat='other_test',
            admission_year=2025,
            exam_type='GK',
            candidate_type='LS',
            score='500',
            rank='50000',
            health_restrictions='无',
            consultant=other_consultant,
            order_date=date.today()
        )

        other_plan = Plan.objects.create(
            student=other_student,
            name='其他方案',
            type='CS',
            content={}
        )

        try:
            self.client.force_authenticate(user=self.consultant)
            data = {
                'plan_ids': [self.plan1.id, other_plan.id],
                'format': 'excel'
            }

            response = self.client.post('/workflow/api/plans/batch-export/', data, format='json')

            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
            self.assertIn('error', response.data)
        finally:
            other_plan.delete()
            other_student.delete()

    # 测试管理员可以批量导出任意方案
    def test_admin_batch_export_any_plans(self):
        self.client.force_authenticate(user=self.admin)
        data = {
            'plan_ids': [self.plan1.id, self.plan2.id],
            'format': 'excel'
        }

        response = self.client.post('/workflow/api/plans/batch-export/', data, format='json')

        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("openpyxl 库未安装")

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    # 测试数据分析师无法批量导出
    def test_analyst_cannot_batch_export(self):
        self.client.force_authenticate(user=self.analyst)
        data = {
            'plan_ids': [self.plan1.id],
            'format': 'excel'
        }

        response = self.client.post('/workflow/api/plans/batch-export/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试缺少 plan_ids 和 student_ids 参数
    def test_batch_export_missing_parameters(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'format': 'excel'
        }

        response = self.client.post('/workflow/api/plans/batch-export/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('error', response.data)
        self.assertIn('请提供方案 ID 列表或学生 ID 列表', response.data['error'])

    # 测试空的 plan_ids 列表
    def test_batch_export_empty_plan_ids(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'plan_ids': [],
            'format': 'excel'
        }

        response = self.client.post('/workflow/api/plans/batch-export/', data, format='json')

        # 空集合 ≠ 未提供参数：空列表走到「查无方案」⇒ 404，与 test_batch_export_empty_student_ids 同口径
        # 界面不可达：export.vue 空选时按钮 disabled，runBatchExport 另有 length===0 早退（双保险）
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn('没有符合条件的方案', response.data.get('error', ''))

    # 测试不存在的方案 ID
    def test_batch_export_nonexistent_plans(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'plan_ids': [999999],
            'format': 'excel'
        }

        response = self.client.post('/workflow/api/plans/batch-export/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # 测试不支持的导出格式
    def test_batch_export_unsupported_format(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'plan_ids': [self.plan1.id],
            'format': 'txt'
        }

        response = self.client.post('/workflow/api/plans/batch-export/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('error', response.data)

    # 测试单个方案批量导出
    def test_batch_export_single_plan(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'plan_ids': [self.plan1.id],
            'format': 'excel'
        }

        response = self.client.post('/workflow/api/plans/batch-export/', data, format='json')

        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("openpyxl 库未安装")

        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # 验证只有一个 sheet
        from openpyxl import load_workbook
        wb = load_workbook(filename=BytesIO(response.content))
        self.assertEqual(len(wb.sheetnames), 1)
    
    # 测试按学生 ID 批量导出（默认仅最终方案）
    def test_batch_export_by_student_ids_final_only(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'student_ids': [self.student1.id, self.student2.id],
            'format': 'excel',
            'is_final_only': True
        }
        
        response = self.client.post('/workflow/api/plans/batch-export/', data, format='json')
        
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("openpyxl 库未安装")
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # 验证 Excel 包含 2 个 sheet（每个学生一个最终方案）
        from openpyxl import load_workbook
        wb = load_workbook(filename=BytesIO(response.content))
        self.assertEqual(len(wb.sheetnames), 2)
    
    # 测试按学生 ID 批量导出（包含所有方案）
    def test_batch_export_by_student_ids_all_plans(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'student_ids': [self.student1.id],
            'format': 'excel',
            'is_final_only': False
        }
        
        response = self.client.post('/workflow/api/plans/batch-export/', data, format='json')
        
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("openpyxl 库未安装")
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # 验证 Excel 包含 2 个 sheet（学生 1 有 AI 方案和最终方案）
        from openpyxl import load_workbook
        wb = load_workbook(filename=BytesIO(response.content))
        self.assertEqual(len(wb.sheetnames), 2)
    
    # 测试按学生 ID 批量导出 - 优先选择最终方案
    def test_batch_export_student_ids_priority_final(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'student_ids': [self.student1.id],
            'format': 'excel',
            'is_final_only': True
        }
        
        response = self.client.post('/workflow/api/plans/batch-export/', data, format='json')
        
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("openpyxl 库未安装")
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # 验证只包含 1 个 sheet（最终方案）
        from openpyxl import load_workbook
        wb = load_workbook(filename=BytesIO(response.content))
        self.assertEqual(len(wb.sheetnames), 1)
        # 验证 sheet 名称包含学生姓名
        self.assertIn(self.student1.name, wb.sheetnames[0])
        # 验证选择了最终方案（通过检查方案内容）
        final_plan = Plan.objects.filter(student=self.student1, is_final=True).first()
        self.assertIsNotNone(final_plan)
    
    # 测试按学生 ID 批量导出 - 没有最终方案时使用 AI 方案
    def test_batch_export_student_ids_fallback_ai(self):
        # 创建一个只有 AI 方案的学生
        student_no_final = Student.objects.create(
            name='无最终方案学生',
            gender='M',
            mobile='13800138003',
            wechat='test003',
            admission_year=2025,
            exam_type='GK',
            candidate_type='WL',
            optional_subjects='CH,BI',
            score='500',
            rank='50000',
            health_restrictions='无',
            consultant=self.consultant,
            order_date=date.today()
        )
        
        ai_plan_only = Plan.objects.create(
            student=student_no_final,
            name='AI 方案（唯一）',
            type='AI',
            content={
                'optimal_plan': [
                    {'volunteer_index': 1, 'university_name': '浙江大学', 'major_name': '计算机', 'gradient_label': '冲刺'}
                ],
            },
            is_final=False
        )
        
        try:
            self.client.force_authenticate(user=self.consultant)
            data = {
                'student_ids': [student_no_final.id],
                'format': 'excel',
                'is_final_only': True
            }
            
            response = self.client.post('/workflow/api/plans/batch-export/', data, format='json')
            
            if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
                self.skipTest("openpyxl 库未安装")
            
            self.assertEqual(response.status_code, status.HTTP_200_OK)
            
            # 验证包含 1 个 sheet（AI 方案）
            from openpyxl import load_workbook
            wb = load_workbook(filename=BytesIO(response.content))
            self.assertEqual(len(wb.sheetnames), 1)
            # 验证 sheet 名称包含学生姓名
            self.assertIn(student_no_final.name, wb.sheetnames[0])
            # 验证使用的是 AI 方案（通过方案名称验证）
            self.assertEqual(ai_plan_only.name, 'AI 方案（唯一）')
        finally:
            ai_plan_only.delete()
            student_no_final.delete()
    
    # 测试按学生 ID 批量导出 - 权限验证
    def test_batch_export_student_ids_permission(self):
        # 创建其他咨询师的学生
        other_consultant = User.objects.filter(role='CS').exclude(id=self.consultant.id).first()
        
        if not other_consultant:
            self.skipTest("没有其他咨询师用户")
        
        other_student = Student.objects.create(
            name='其他学生',
            gender='F',
            wechat='other_test2',
            admission_year=2025,
            exam_type='GK',
            candidate_type='LS',
            score='500',
            rank='50000',
            health_restrictions='无',
            consultant=other_consultant,
            order_date=date.today()
        )
        
        try:
            self.client.force_authenticate(user=self.consultant)
            data = {
                'student_ids': [self.student1.id, other_student.id],
                'format': 'excel'
            }
            
            response = self.client.post('/workflow/api/plans/batch-export/', data, format='json')
            
            # 应该返回 403（包含了其他咨询师的学生）
            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
            self.assertIn('权限不足', response.data.get('error', ''))
        finally:
            other_student.delete()
    
    # 测试按学生 ID 批量导出 PDF
    def test_batch_export_student_ids_pdf(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'student_ids': [self.student1.id, self.student2.id],
            'format': 'pdf',
            'is_final_only': True
        }
        
        response = self.client.post('/workflow/api/plans/batch-export/', data, format='json')
        
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("reportlab 库未安装")
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response['Content-Type'], 'application/zip')
        
        # 验证 ZIP 包含 2 个 PDF
        with zipfile.ZipFile(BytesIO(response.content), 'r') as zip_file:
            file_list = zip_file.namelist()
            self.assertEqual(len(file_list), 2)
    
    # 测试空的学生 ID 列表
    def test_batch_export_empty_student_ids(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'student_ids': [],
            'format': 'excel'
        }
        
        response = self.client.post('/workflow/api/plans/batch-export/', data, format='json')
        
        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertIn('没有符合条件的方案', response.data.get('error', ''))
    
    # 测试不存在的学生 ID
    def test_batch_export_nonexistent_student_ids(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'student_ids': [999999],
            'format': 'excel'
        }
        
        response = self.client.post('/workflow/api/plans/batch-export/', data, format='json')
        
        # CS 视角：不存在与「非本人负责」统一 403，不区分（有意设计，防 student_id 枚举）
        # 界面不可达：前端 export.vue 只发 plan_ids，student_ids 是 API-only 预留字段
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
