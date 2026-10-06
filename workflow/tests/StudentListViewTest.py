from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from workflow.models import Student
from datetime import date

User = get_user_model()

class StudentListViewTest(APITestCase):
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
            order_date=date.today().isoformat()
        )

    # 测试咨询师只能看到自己负责的考生
    def test_consultant_can_see_own_students(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get('/workflow/api/students/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['data']), 1)
        self.assertEqual(response.data['data'][0]['name'], '张三')

    # 测试管理员可以看到所有考生
    def test_admin_can_see_all_students(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.get('/workflow/api/students/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data['data']), 2)

    # 测试数据分析师无法访问考生列表
    def test_analyst_cannot_access_students(self):
        self.client.force_authenticate(user=self.analyst)
        response = self.client.get('/workflow/api/students/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试咨询师创建考生时自动指派给自己
    def test_consultant_create_student_auto_assign(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'name': '王五',
            'gender': 'M',
            'mobile': '13800138003',
            'wechat': 'wangwu789',
            'admission_year': 2024,
            'exam_type': 'GK',
            'candidate_type': 'LS',
            'optional_subjects': 'PO,GE',
            'score': '620',
            'rank': '2000',
            'health_restrictions': '无',
            'order_date': date.today().isoformat()  # 使用 ISO 格式的日期字符串
        }

        response = self.client.post('/workflow/api/students/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['data']['consultant_name'], self.consultant.username)

    # 测试考生搜索功能
    # def test_student_search_functionality(self):
    #     self.client.force_authenticate(user=self.admin)
    #     response = self.client.get('/workflow/api/students/?search=张')
    #     print(response.data)
    #
    #     self.assertEqual(response.status_code, status.HTTP_200_OK)
    #     self.assertEqual(len(response.data['data']), 1)
    #     self.assertEqual(response.data['data'][0]['name'], '张三')
