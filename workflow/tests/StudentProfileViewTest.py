from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from workflow.models import Student, StudentProfile
from datetime import date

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

class StudentProfileViewTest(APITestCase):
    # 测试前置设置
    def setUp(self):
        # 使用现有用户进行测试
        self.consultant = _ensure_user('testcs', 'CS')
        self.analyst = _ensure_user('testas', 'AS')
        self.admin = _ensure_user('testia', 'IA')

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

    # 测试咨询师可以为自己负责的考生创建档案
    def test_consultant_can_create_own_student_profile(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'raw_demand': '想报计算机专业，就业前景好',
            'preferences': {'专业偏好': ['计算机', '软件工程']},
            'geo_recommendations': {'推荐城市': ['北京', '上海']},
            'notes': '重点关注薪资水平'
        }

        response = self.client.post(f'/workflow/api/students/{self.student1.id}/profile/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['message'], '考生档案创建成功')

    # 测试咨询师不能为其他咨询师负责的考生创建档案
    def test_consultant_cannot_create_others_student_profile(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'raw_demand': '测试需求',
            'preferences': {},
            'geo_recommendations': {},
            'notes': '测试备注'
        }

        response = self.client.post(f'/workflow/api/students/{self.student2.id}/profile/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data['message'], '权限不足：只能为自己负责的考生创建档案')

    # 测试管理员可以为任意考生创建档案
    def test_admin_can_create_any_student_profile(self):
        self.client.force_authenticate(user=self.admin)
        data = {
            'raw_demand': '大管理需求',
            'preferences': {'专业': ['管理学']},
            'geo_recommendations': {'城市': ['广州']},
            'notes': '管理备注'
        }

        response = self.client.post(f'/workflow/api/students/{self.student1.id}/profile/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)

    # 测试成功获取考生档案
    def test_get_student_profile_success(self):
        # 先创建档案
        profile = StudentProfile.objects.create(
            student=self.student1,
            raw_demand='原始需求',
            preferences={'test': 'data'},
            geo_recommendations={'city': 'Beijing'}
        )

        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/students/{self.student1.id}/profile/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['data']['raw_demand'], '原始需求')

    # 测试获取不存在的档案
    def test_get_nonexistent_profile(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/students/{self.student1.id}/profile/')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['message'], '档案记录不存在')

    # 测试更新已存在的档案
    def test_update_existing_profile(self):
        # 先创建档案
        profile = StudentProfile.objects.create(
            student=self.student1,
            raw_demand='原始需求',
            preferences={},
            geo_recommendations={}
        )

        self.client.force_authenticate(user=self.consultant)
        data = {
            'raw_demand': '更新后的需求',
            'notes': '更新后的备注'
        }

        response = self.client.put(f'/workflow/api/students/{self.student1.id}/profile/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data['message'], '考生档案更新成功')

    # 测试更新不存在的档案
    def test_update_nonexistent_profile(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'raw_demand': '测试需求',
            'notes': '测试备注'
        }

        response = self.client.put(f'/workflow/api/students/{self.student1.id}/profile/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(response.data['message'], '档案不存在，请先创建')