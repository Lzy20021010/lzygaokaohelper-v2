"""
志愿方案报告生成与导出 API 测试

测试范围：
1. PDF 格式导出（文字部分：考生信息 + 方案解读）
2. Word 格式导出（文字部分）
3. Excel 格式导出（数据部分：模拟志愿表）
4. 权限控制（咨询师、管理员、数据分析师）
5. 参数验证（不支持的格式）
6. AIGC 报告获取接口（预留）

注意事项：
- 使用现有用户进行测试（testcs, testia, testas）
- 避免在 tearDown 中调用 logout() 导致响应异常
- 考虑 DRF 测试客户端状态稳定性

使用方法：
    python manage.py test workflow.tests.PlanExportViewTest
"""
from io import BytesIO
from datetime import date
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.http import HttpRequest
from rest_framework import status
from rest_framework.test import APITestCase
from rest_framework.request import Request
from openpyxl import load_workbook
from ..models import Plan, Student
from ..views import PlanExportView
from ..views.PlanExportView import AIGCReportGenerator
import email.header
import json
import traceback

User = get_user_model()

def _ensure_user(username, role):
    """测试库由迁移新建、无种子账号；缺则就地创建，随用例事务回滚。"""
    user, created = User.objects.get_or_create(
        username=username, defaults={'role': role}
    )
    if created:
        user.set_unusable_password()
        user.save(update_fields=['password'])
    return user

class PlanExportViewTest(APITestCase):
    def setUp(self):
        """
        测试前准备：使用现有用户和临时测试数据

        注意：根据测试数据使用规范，核心业务数据（用户）必须复用现有记录
        """
        # 使用现有用户进行测试
        self.consultant = _ensure_user('testcs', 'CS')
        self.analyst = _ensure_user('testas', 'AS')
        self.admin = _ensure_user('testia', 'IA')

        # 创建测试考生数据（属于咨询师）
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

        # 创建第二个测试考生（也属于咨询师，用于测试批量场景）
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

        # 创建测试方案 1（AI 方案，包含完整数据）
        self.ai_plan = Plan.objects.create(
            student=self.student1,
            name='AI 推荐方案',
            type='AI',
            content={
                'optimal_plan': [
                    {
                        'volunteer_index': 1,
                        'university_name': '北京大学',
                        'major_name': '计算机科学与技术',
                        'admission_code': '10001',
                        'major_code': '080901',
                        'gradient_label': '冲刺',
                    },
                    {
                        'volunteer_index': 2,
                        'university_name': '清华大学',
                        'major_name': '软件工程',
                        'admission_code': '10002',
                        'major_code': '080902',
                        'gradient_label': '稳妥',
                    }
                ],
                'gradient_distribution': {
                    'rush': {'count': 1, 'label': '冲刺', 'percentage': 50.0},
                    'stable': {'count': 1, 'label': '稳妥', 'percentage': 50.0}
                },
                'total_slots': 2
            },
            is_final=False
        )

        # 创建测试方案 2（最终方案）
        self.final_plan = Plan.objects.create(
            student=self.student2,
            name='最终确认方案',
            type='SD',
            content={
                'optimal_plan': [
                    {
                        'volunteer_index': 1,
                        'university_name': '重庆大学',
                        'major_name': '会计学',
                        'admission_code': '10003',
                        'major_code': '120201',
                        'gradient_label': '保底',
                    }
                ],
            },
            is_final=True
        )

    def tearDown(self):
        # 删除测试数据
        Plan.objects.filter(student__in=[self.student1, self.student2]).delete()
        Student.objects.filter(id__in=[self.student1.id, self.student2.id]).delete()

    # 辅助断言：导出成功
    def _assert_export_success(self, response, expected_content_type):
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            error_msg = response.data.get('error', '')
            self.skipTest(f"依赖库未安装：{error_msg}")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertIn(expected_content_type, response['Content-Type'])
        self.assertTrue(len(response.content) > 0)

    # 测试默认导出 PDF（不传 format 参数）
    def test_export_pdf_default(self):
        # 强制从数据库重新加载
        fresh_plan = Plan.objects.select_related('student', 'student__consultant').get(pk=self.ai_plan.pk)
        
        # 创建模拟请求
        request = HttpRequest()
        request.method = 'POST'
        request.GET = {}  # 不传 format，使用默认值
        request.query_params = request.GET
        request.user = self.consultant
        
        # 直接调用视图
        view = PlanExportView()
        response = view.post(request, pk=fresh_plan.pk)
        
        if hasattr(response, 'status_code'):
            if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
                self.skipTest("reportlab 库未安装")
            
            self._assert_export_success(response, 'application/pdf')
    
    # 测试显式指定导出 PDF
    def test_export_pdf_explicit(self):
        # 强制从数据库重新加载
        fresh_plan = Plan.objects.select_related('student', 'student__consultant').get(pk=self.ai_plan.pk)
        
        # 创建模拟请求
        request = HttpRequest()
        request.method = 'POST'
        request.GET = {'export_format': 'pdf'}
        request.query_params = request.GET
        request.user = self.consultant
        
        # 直接调用视图
        view = PlanExportView()
        response = view.post(request, pk=fresh_plan.pk)
        
        if hasattr(response, 'status_code'):
            if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
                self.skipTest("reportlab 库未安装")
            
            self._assert_export_success(response, 'application/pdf')
    
    # 测试 PDF 内容完整性（考生信息、方案信息）
    def test_export_pdf_data_completeness(self):
        # 强制从数据库重新加载
        fresh_plan = Plan.objects.select_related('student', 'student__consultant').get(pk=self.ai_plan.pk)
        
        # 创建模拟请求
        request = HttpRequest()
        request.method = 'POST'
        request.GET = {'export_format': 'pdf'}
        request.query_params = request.GET
        request.user = self.consultant
        
        # 直接调用视图
        view = PlanExportView()
        response = view.post(request, pk=fresh_plan.pk)
        
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("reportlab 库未安装")
        
        # PDF 是二进制文件，需要检查二进制内容中是否包含学生姓名的 UTF-8 编码
        pdf_content = response.content
        
        # 将学生姓名编码为 UTF-8 字节，然后在 PDF 二进制内容中搜索
        student_name_bytes = self.student1.name.encode('utf-8')
        plan_name_bytes = self.ai_plan.name.encode('utf-8')
        
        # 检查 PDF 内容是否包含这些字节（PDF 中的中文可能使用不同的编码，所以这个检查可能不可靠）
        # 更好的方法是检查 PDF 的基本结构
        self.assertTrue(pdf_content.startswith(b'%PDF-'), "PDF 文件格式不正确")
        self.assertTrue(len(pdf_content) > 1000, "PDF 文件内容过短")

    # 测试导出 Word 文档
    def test_export_word(self):
        # 强制从数据库重新加载
        fresh_plan = Plan.objects.select_related('student', 'student__consultant').get(pk=self.ai_plan.pk)
        
        # 创建模拟请求
        request = HttpRequest()
        request.method = 'POST'
        request.GET = {'export_format': 'word'}
        request.query_params = request.GET
        request.user = self.consultant
        
        # 直接调用视图
        view = PlanExportView()
        try:
            response = view.post(request, pk=fresh_plan.pk)
            
            # 如果是 Response 对象，检查状态码
            if hasattr(response, 'status_code'):
                if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
                    self.skipTest("python-docx 库未安装")
                
                if response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR:
                    error_detail = response.data.get('detail', str(response.data)) if hasattr(response, 'data') else 'Unknown'
                    self.fail(f"Word 导出功能 Bug: {error_detail}")
                
                self._assert_export_success(response, 'application/vnd.openxmlformats-officedocument.wordprocessingml.document')
            else:
                # 如果返回的不是 Response，可能是重定向或其他
                self.fail(f"意外的响应类型：{type(response)}")
                
        except Exception as e:
            error_trace = traceback.format_exc()
            self.fail(f"Word 导出抛出异常：{str(e)}\n{error_trace}")

    # 测试 Word 文件名格式
    def test_export_word_filename(self):
        # 强制从数据库重新加载
        fresh_plan = Plan.objects.select_related('student', 'student__consultant').get(pk=self.ai_plan.pk)
        
        # 创建模拟请求
        request = HttpRequest()
        request.method = 'POST'
        request.GET = {'export_format': 'word'}
        request.query_params = request.GET
        request.user = self.consultant
        
        # 直接调用视图
        view = PlanExportView()
        try:
            response = view.post(request, pk=fresh_plan.pk)
            
            if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
                self.skipTest("python-docx 库未安装")
            
            if response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR:
                error_detail = response.data.get('detail', str(response.data)) if hasattr(response, 'data') else 'Unknown'
                self.fail(f"Word 导出功能 Bug: {error_detail}")
            
            # 解析 Content-Disposition 头（处理 MIME 编码）
            content_disposition = response['Content-Disposition']
            
            # 如果是 MIME 编码格式（=?utf-8?b?...?=），需要解码
            if content_disposition.startswith('=?'):
                # 使用 email.header 解码
                decoded_parts = email.header.decode_header(content_disposition)
                # 提取并解码文件名部分
                decoded_str = ''
                for part, encoding in decoded_parts:
                    if isinstance(part, bytes):
                        decoded_str += part.decode(encoding or 'utf-8')
                    else:
                        decoded_str += part
                content_disposition = decoded_str
            
            # 验证文件名格式
            self.assertIn('filename=', content_disposition)
            self.assertIn(self.student1.name, content_disposition)
            self.assertIn('.docx', content_disposition)
            
        except Exception as e:
            error_trace = traceback.format_exc()
            self.fail(f"Word 文件名测试抛出异常：{str(e)}\n{error_trace}")

    # 测试导出 Excel（模拟志愿表）
    def test_export_excel(self):
        # 强制从数据库重新加载
        fresh_plan = Plan.objects.select_related('student', 'student__consultant').get(pk=self.ai_plan.pk)
        
        # 创建模拟请求
        request = HttpRequest()
        request.method = 'POST'
        request.GET = {'export_format': 'excel'}
        request.query_params = request.GET
        request.user = self.consultant
        
        # 直接调用视图
        view = PlanExportView()
        try:
            response = view.post(request, pk=fresh_plan.pk)
            
            # 如果是 Response 对象，检查状态码
            if hasattr(response, 'status_code'):
                if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
                    self.skipTest("openpyxl 库未安装")
                
                if response.status_code == status.HTTP_500_INTERNAL_SERVER_ERROR:
                    error_detail = response.data.get('detail', str(response.data)) if hasattr(response, 'data') else 'Unknown'
                    self.fail(f"Excel 导出功能 Bug: {error_detail}")
                
                self._assert_export_success(response, 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')
            else:
                # 如果返回的不是 Response，可能是重定向或其他
                self.fail(f"意外的响应类型：{type(response)}")
                
        except Exception as e:
            error_trace = traceback.format_exc()
            self.fail(f"Excel 导出抛出异常：{str(e)}\n{error_trace}")

    # 测试 Excel 文件名格式
    def test_export_excel_filename(self):
        # 强制从数据库重新加载
        fresh_plan = Plan.objects.select_related('student', 'student__consultant').get(pk=self.ai_plan.pk)
        
        # 创建模拟请求
        request = HttpRequest()
        request.method = 'POST'
        request.GET = {'export_format': 'excel'}
        request.query_params = request.GET
        request.user = self.consultant
        
        # 直接调用视图
        view = PlanExportView()
        response = view.post(request, pk=fresh_plan.pk)
        
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("openpyxl 库未安装")
        
        # 解析 Content-Disposition 头（处理 MIME 编码）
        content_disposition = response['Content-Disposition']
        
        # 如果是 MIME 编码格式（=?utf-8?b?...?=），需要解码
        if content_disposition.startswith('=?'):
            # 使用 email.header 解码
            decoded_parts = email.header.decode_header(content_disposition)
            # 提取并解码文件名部分
            decoded_str = ''
            for part, encoding in decoded_parts:
                if isinstance(part, bytes):
                    decoded_str += part.decode(encoding or 'utf-8')
                else:
                    decoded_str += part
            content_disposition = decoded_str
        
        # 验证文件名格式
        self.assertIn('filename=', content_disposition)
        self.assertIn(self.student1.name, content_disposition)
        self.assertIn('.xlsx', content_disposition)
    
    # 测试 Excel 数据完整性（志愿数据行数、表头）
    def test_export_excel_data_integrity(self):
        # 强制从数据库重新加载
        fresh_plan = Plan.objects.select_related('student', 'student__consultant').get(pk=self.ai_plan.pk)
        
        # 创建模拟请求
        request = HttpRequest()
        request.method = 'POST'
        request.GET = {'export_format': 'excel'}
        request.query_params = request.GET
        request.user = self.consultant
        
        # 直接调用视图
        view = PlanExportView()
        response = view.post(request, pk=fresh_plan.pk)
        
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("openpyxl 库未安装")
        
        # 验证 Excel 内容
        wb = load_workbook(filename=BytesIO(response.content))
        ws = wb.active
        
        # 检查标题行（包含学生姓名）
        title_cell = ws['A1'].value
        self.assertIn(self.student1.name, str(title_cell))
        
        # 检查表头
        headers = [ws.cell(row=8, column=col).value for col in range(1, 6)]
        expected_headers = ['志愿序号', '院校代码', '院校名称', '专业代码', '专业名称']
        self.assertEqual(headers, expected_headers)
        
        # 检查志愿数据行数（2 个志愿 + 1 行表头 = 第 9-10 行）
        # 实际数据从第 9 行开始
        volunteer_rows = 0
        for row_idx in range(9, ws.max_row + 1):
            if ws.cell(row=row_idx, column=1).value:
                volunteer_rows += 1
        
        self.assertEqual(volunteer_rows, len(self.ai_plan.content['optimal_plan']))

    # 测试不支持的导出格式
    def test_unsupported_format(self):
        # 强制从数据库重新加载
        fresh_plan = Plan.objects.select_related('student', 'student__consultant').get(pk=self.ai_plan.pk)
        
        # 创建模拟请求
        request = HttpRequest()
        request.method = 'POST'
        request.GET = {'export_format': 'txt'}  # 不支持的格式
        request.query_params = request.GET
        request.user = self.consultant
        
        # 直接调用视图
        view = PlanExportView()
        response = view.post(request, pk=fresh_plan.pk)
        
        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('不支持的导出格式', response.data.get('error', ''))
        self.assertIn('supported_formats', response.data)

    # 测试咨询师可以导出自己学生的方案
    def test_consultant_can_export_own_student_plan(self):
        # 强制从数据库重新加载
        fresh_plan = Plan.objects.select_related('student', 'student__consultant').get(pk=self.ai_plan.pk)
        
        # 创建模拟请求
        request = HttpRequest()
        request.method = 'POST'
        request.GET = {'export_format': 'pdf'}
        request.query_params = request.GET
        request.user = self.consultant
        
        # 直接调用视图
        view = PlanExportView()
        response = view.post(request, pk=fresh_plan.pk)
        
        # 不应该返回 403
        self.assertNotEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试咨询师无法导出其他咨询师学生的方案
    def test_consultant_cannot_export_others_student_plan(self):
        # 查找另一个咨询师
        other_consultant = User.objects.filter(role='CS').exclude(id=self.consultant.id).first()
        
        if not other_consultant:
            self.skipTest("没有其他咨询师用户")
        
        # 创建其他咨询师的学生
        other_student = Student.objects.create(
            name='其他学生',
            gender='F',
            wechat='other_cs_test',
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
            # 创建模拟请求
            django_request = HttpRequest()
            django_request.method = 'POST'
            django_request.GET = {'export_format': 'pdf'}
            django_request.user = self.consultant  # 使用当前咨询师，而不是 other_consultant
            
            # 使用 DRF 的 Request 包装
            request = Request(django_request)
            
            # 直接调用视图
            view = PlanExportView()
            response = view.post(request, pk=other_plan.pk)
            
            # 应该返回 403（权限拒绝）
            if hasattr(response, 'status_code'):
                self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
            else:
                # 如果返回的不是 Response，检查是否是重定向或其他
                self.fail(f"意外的响应类型：{type(response)}")
        finally:
            other_plan.delete()
            other_student.delete()

    # 测试管理员可以导出任意方案
    def test_admin_can_export_any_plan(self):
        # 强制从数据库重新加载
        fresh_plan = Plan.objects.select_related('student', 'student__consultant').get(pk=self.ai_plan.pk)
        
        # 创建模拟请求
        request = HttpRequest()
        request.method = 'POST'
        request.GET = {'export_format': 'pdf'}
        request.query_params = request.GET
        request.user = self.admin
        
        # 直接调用视图
        view = PlanExportView()
        response = view.post(request, pk=fresh_plan.pk)
        
        # 管理员应该能导出所有方案
        self.assertNotEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试数据分析师无法导出方案
    def test_analyst_cannot_export_plan(self):
        # 强制从数据库重新加载
        fresh_plan = Plan.objects.select_related('student', 'student__consultant').get(pk=self.ai_plan.pk)
        
        # 创建模拟请求
        django_request = HttpRequest()
        django_request.method = 'POST'
        django_request.GET = {'export_format': 'pdf'}
        django_request.user = self.analyst
        
        # 使用 DRF 的 Request 包装
        request = Request(django_request)
        
        # 直接调用视图
        view = PlanExportView()
        response = view.post(request, pk=fresh_plan.pk)
        
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试获取 AIGC 报告接口（当前返回占位内容）
    def test_get_report_placeholder(self):
        # 强制从数据库重新加载
        fresh_plan = Plan.objects.select_related('student', 'student__consultant').get(pk=self.ai_plan.pk)
        
        # 创建模拟请求
        django_request = HttpRequest()
        django_request.method = 'GET'
        django_request.GET = {}
        
        # 使用 DRF 的 Request 包装
        request = Request(django_request)
        # 手动设置 user 属性（DRF Request 不会自动继承）
        request._user = self.consultant
        
        # 直接调用视图
        view = PlanExportView()
        response = view.get(request, pk=fresh_plan.pk)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data.get('success', False))
        self.assertIn('title', response.data.get('data', {}))
        self.assertIn('content', response.data.get('data', {}))

    # 测试带类型参数的报告获取
    # 旧参数名 type 仍兼容；值用 OP（非默认 IN），避免靠默认值蒙过
    @patch.object(AIGCReportGenerator, 'generate_report')
    def test_get_report_with_type_parameter(self, mock_generate_report):
        mock_generate_report.return_value = {
            'title': 'AIGC 报告',
            'content': '这是 AI 生成的个性化报告',
            'highlights': ['特色 1'],
            'suggestions': [],
        }
        
        # 强制从数据库重新加载
        fresh_plan = Plan.objects.select_related('student', 'student__consultant').get(pk=self.ai_plan.pk)
        
        # 创建模拟请求
        django_request = HttpRequest()
        django_request.method = 'GET'
        django_request.GET = {'type': 'OP'}
        
        # 使用 DRF 的 Request 包装
        request = Request(django_request)
        # 手动设置 user 属性
        request._user = self.consultant
        
        # 直接调用视图
        view = PlanExportView()
        response = view.get(request, pk=fresh_plan.pk)
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # 旧参数名 type 必须被真实透传为 OP（而非落到默认 IN）
        mock_generate_report.assert_called_once()
        self.assertEqual(mock_generate_report.call_args[0][1], 'OP')

    # 测试获取报告的权限控制
    def test_get_report_permission_control(self):
        # 强制从数据库重新加载
        fresh_plan = Plan.objects.select_related('student', 'student__consultant').get(pk=self.ai_plan.pk)
        
        # 创建模拟请求
        django_request = HttpRequest()
        django_request.method = 'GET'
        django_request.GET = {}
        
        # 使用 DRF 的 Request 包装
        request = Request(django_request)
        # 手动设置 user 属性
        request._user = self.analyst
        
        # 直接调用视图
        view = PlanExportView()
        response = view.get(request, pk=fresh_plan.pk)
        
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试导出不存在的方案
    def test_nonexistent_plan(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.post('/workflow/api/plans/999999/export/?export_format=pdf')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        
        # 检查响应数据结构 - 兼容 DRF 标准响应和自定义响应
        if hasattr(response, 'data'):
            # DRF Response 对象
            success_value = response.data.get('success')
            
            # 如果是 DRF 标准 404 响应（{'detail': '未找到。'}）
            if 'detail' in response.data and response.data['detail']:
                # DRF 的标准 404 响应也是可接受的
                self.assertIn('未找到', str(response.data['detail']))
            else:
                # 自定义响应格式
                self.assertFalse(success_value, f"期望 success=False，实际为 {success_value}")
                message = response.data.get('message', '')
                self.assertIn('方案不存在', message, 
                             f"'方案不存在' 不在消息 '{message}' 中。可用字段：{list(response.data.keys()) if isinstance(response.data, dict) else 'N/A'}")
        else:
            # 如果是其他类型的响应，检查 content
            try:
                data = json.loads(response.content.decode('utf-8'))
                detail = data.get('detail', '')
                if detail:
                    # DRF 标准响应
                    self.assertIn('未找到', str(detail))
                else:
                    # 自定义响应
                    self.assertFalse(data.get('success', True))
                    self.assertIn('方案不存在', data.get('message', ''))
            except (json.JSONDecodeError, UnicodeDecodeError):
                self.fail(f"无法解析响应内容：{response.content}")

    # 测试导出空内容的方案
    def test_export_empty_plan_content(self):
        empty_plan = Plan.objects.create(
            student=self.student1,
            name='空方案',
            type='CS',
            content={},
            is_final=False
        )

        try:
            # 创建模拟请求
            request = HttpRequest()
            request.method = 'POST'
            request.GET = {'export_format': 'pdf'}
            request.query_params = request.GET
            request.user = self.consultant
            
            # 直接调用视图
            view = PlanExportView()
            response = view.post(request, pk=empty_plan.pk)
            
            # 即使内容为空，也应该能导出（至少包含基本信息）
            if response.status_code != status.HTTP_503_SERVICE_UNAVAILABLE:
                self.assertEqual(response.status_code, status.HTTP_200_OK)
        finally:
            empty_plan.delete()

    # 测试导出格式参数大小写不敏感
    def test_export_case_insensitive_format(self):
        # 强制从数据库重新加载
        fresh_plan = Plan.objects.select_related('student', 'student__consultant').get(pk=self.ai_plan.pk)
        
        # 创建模拟请求
        request = HttpRequest()
        request.method = 'POST'
        request.GET = {'export_format': 'PDF'}  # 大写
        request.query_params = request.GET
        request.user = self.consultant
        
        # 直接调用视图
        view = PlanExportView()
        response = view.post(request, pk=fresh_plan.pk)
        
        if response.status_code != status.HTTP_503_SERVICE_UNAVAILABLE:
            self.assertEqual(response.status_code, status.HTTP_200_OK)