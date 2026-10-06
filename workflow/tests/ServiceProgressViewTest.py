from datetime import date, datetime
from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from ..models import Student, ServiceProgress

User = get_user_model()

class ServiceProgressViewTest(APITestCase):
    # 测试前置设置
    def setUp(self):
        # 使用现有用户进行测试
        self.consultant = User.objects.get(username='testcs')
        self.analyst = User.objects.get(username='testas')
        self.admin = User.objects.get(username='testia')

        # 创建测试考生数据
        self.student1 = Student.objects.create(
            name='张三',
            gender='M',
            mobile='13800138001',
            wechat='zhangsan123',
            admission_year=2024,
            exam_type='GK',
            candidate_type='WL',
            optional_subjects='CH,GE',
            score='650',
            rank='1500',
            health_restrictions='无',
            consultant=self.consultant,
            order_date=date.today()
        )

        self.student2 = Student.objects.create(
            name='李四',
            gender='F',
            mobile='13800138002',
            wechat='lisi456',
            admission_year=2024,
            exam_type='VE',
            candidate_type='GS',
            score='450',
            rank='5000',
            health_restrictions='无',
            consultant=self.admin,
            order_date=date.today()
        )

    # 测试咨询师可以查看自己负责学生的进度记录
    def test_consultant_can_view_own_student_progress(self):
        # 先创建进度记录
        progress = ServiceProgress.objects.create(
            student=self.student1,
            status='PA',  # 已付费状态
            last_contact=datetime.now(),
            next_step='进行数据分析',
            history=[{'action': 'created', 'timestamp': datetime.now().isoformat()}]
        )

        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/students/{self.student1.id}/progress/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['success'], True)
        self.assertEqual(response.data['data']['status'], 'PA')
        self.assertEqual(response.data['data']['student_name'], '张三')

    # 测试咨询师无法查看其他咨询师负责学生的进度记录
    def test_consultant_cannot_view_others_student_progress(self):
        # 为管理员学生创建进度记录
        progress = ServiceProgress.objects.create(
            student=self.student2,
            status='IN',  # 待咨询状态
            next_step='初次沟通'
        )

        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/students/{self.student2.id}/progress/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data['success'], False)
        self.assertEqual(response.data['message'], '权限不足：只能查看自己负责的学生进度')

    # 测试管理员可以查看任意学生的进度记录
    def test_admin_can_view_any_student_progress(self):
        # 为咨询师学生创建进度记录
        progress = ServiceProgress.objects.create(
            student=self.student1,
            status='AN',  # 分析中状态
            next_step='完成初步分析报告'
        )

        self.client.force_authenticate(user=self.admin)
        response = self.client.get(f'/workflow/api/students/{self.student1.id}/progress/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['success'], True)
        self.assertEqual(response.data['data']['status'], 'AN')

    # 测试数据分析师无法查看进度记录
    def test_analyst_cannot_view_progress(self):
        self.client.force_authenticate(user=self.analyst)
        response = self.client.get(f'/workflow/api/students/{self.student1.id}/progress/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试咨询师可以为自己负责的学生创建进度记录
    def test_consultant_can_create_own_student_progress(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'status': 'PA',
            'last_contact': datetime.now().isoformat(),
            'next_step': '安排下次沟通时间',
            'history': [{'action': 'initial_contact', 'timestamp': datetime.now().isoformat()}]
        }

        response = self.client.post(f'/workflow/api/students/{self.student1.id}/progress/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['success'], True)
        self.assertEqual(response.data['message'], '进度记录创建成功')
        self.assertEqual(response.data['data']['status'], 'PA')
        self.assertEqual(response.data['data']['student_name'], '张三')

    # 测试咨询师不能为其他咨询师负责的学生创建进度记录
    def test_consultant_cannot_create_others_student_progress(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'status': 'IN',
            'next_step': '测试创建'
        }

        response = self.client.post(f'/workflow/api/students/{self.student2.id}/progress/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data['success'], False)
        self.assertEqual(response.data['message'], '权限不足：只能为自己的学生创建进度记录')

    # 测试管理员可以为任意学生创建进度记录
    def test_admin_can_create_any_student_progress(self):
        self.client.force_authenticate(user=self.admin)
        data = {
            'status': 'DR',
            'next_step': '准备方案初稿',
            'history': []
        }

        response = self.client.post(f'/workflow/api/students/{self.student1.id}/progress/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['data']['status'], 'DR')

    # 测试重复创建进度记录
    def test_cannot_create_duplicate_progress(self):
        # 先创建进度记录
        ServiceProgress.objects.create(
            student=self.student1,
            status='IN'
        )

        self.client.force_authenticate(user=self.consultant)
        data = {
            'status': 'PA',
            'next_step': '测试重复创建'
        }

        response = self.client.post(f'/workflow/api/students/{self.student1.id}/progress/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(response.data['success'], False)
        self.assertEqual(response.data['message'], '进度记录已存在，请使用PUT方法更新')

    # 测试进度记录更新功能
    def test_update_existing_progress(self):
        # 先创建进度记录
        progress = ServiceProgress.objects.create(
            student=self.student1,
            status='IN',
            next_step='初始步骤'
        )

        self.client.force_authenticate(user=self.consultant)
        data = {
            'status': 'PA',
            'next_step': '更新后的步骤',
            'last_contact': datetime.now().isoformat()
        }

        response = self.client.put(f'/workflow/api/students/{self.student1.id}/progress/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['success'], True)
        self.assertEqual(response.data['message'], '进度记录更新成功')
        self.assertEqual(response.data['data']['status'], 'PA')
        self.assertEqual(response.data['data']['next_step'], '更新后的步骤')

    # 测试更新不存在的进度记录
    def test_update_nonexistent_progress(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'status': 'PA',
            'next_step': '测试更新'
        }

        response = self.client.put(f'/workflow/api/students/{self.student1.id}/progress/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['success'], False)
        self.assertEqual(response.data['message'], '进度记录不存在，请先创建')

    # 测试进度状态变更历史记录
    def test_progress_status_history_tracking(self):
        # 先创建进度记录
        progress = ServiceProgress.objects.create(
            student=self.student1,
            status='IN',
            history=[]
        )

        self.client.force_authenticate(user=self.consultant)
        data = {
            'status': 'PA'  # 从待咨询变为已付费
        }

        response = self.client.put(f'/workflow/api/students/{self.student1.id}/progress/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        # 验证历史记录被正确添加
        self.assertTrue(len(response.data['data']['history']) > 0)
        history_item = response.data['data']['history'][-1]
        self.assertEqual(history_item['action'], 'status_change')
        self.assertEqual(history_item['from_status'], 'IN')
        self.assertEqual(history_item['to_status'], 'PA')

    # 测试获取不存在的进度记录
    def test_get_nonexistent_progress(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/students/{self.student1.id}/progress/')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['success'], False)
        self.assertEqual(response.data['message'], '进度记录不存在')