from django.contrib.auth import get_user_model
from rest_framework.test import APITestCase
from rest_framework import status
from workflow.models import Student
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

class StudentListViewTest(APITestCase):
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

    # W-5 回归护栏①：管理员带 consultant_id 创建考生 → 负责咨询师真正落库（缺陷本体）
    def test_admin_create_student_with_consultant_id_assigns_owner(self):
        self.client.force_authenticate(user=self.admin)
        data = {
            'name': '赵六',
            'gender': 'F',
            'mobile': '13900139001',
            'wechat': 'w5-regress-owner-01',
            'admission_year': 2026,
            'exam_type': 'GK',
            'candidate_type': 'WL',
            'optional_subjects': 'CH,BI',
            'score': '600',
            'rank': '3000',
            'health_restrictions': '无',
            'order_date': date.today().isoformat(),
            'consultant_id': self.consultant.id,
        }

        response = self.client.post('/workflow/api/students/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        self.assertEqual(response.data['data']['consultant_name'], self.consultant.username)
        new_student = Student.objects.get(wechat='w5-regress-owner-01')
        self.assertEqual(new_student.consultant_id, self.consultant.id)

    # W-5 回归护栏②：consultant_id 指向数据分析师(AS) → 400（校验未被归一层绕过）
    def test_admin_create_student_with_analyst_consultant_rejected(self):
        self.client.force_authenticate(user=self.admin)
        data = {
            'name': '钱七',
            'gender': 'M',
            'mobile': '13900139002',
            'wechat': 'w5-regress-as-01',
            'admission_year': 2026,
            'exam_type': 'GK',
            'candidate_type': 'WL',
            'optional_subjects': 'CH,BI',
            'score': '610',
            'rank': '2900',
            'health_restrictions': '无',
            'order_date': date.today().isoformat(),
            'consultant_id': self.analyst.id,
        }

        response = self.client.post('/workflow/api/students/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)

        # 对照：既有 consultant 键名同样被 AS 校验拒绝（行为一致）
        data['consultant'] = data.pop('consultant_id')
        data['wechat'] = 'w5-regress-as-02'
        response2 = self.client.post('/workflow/api/students/', data, format='json')

        self.assertEqual(response2.status_code, status.HTTP_400_BAD_REQUEST)

    # CR-005 扩①：带 3 新字段创建考生 → API 返回与入参逐字相等 + ORM 真实落库 + 缓存字典含 3 键（防假通过B/C）
    def test_create_student_with_cr005_fields_roundtrip(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'name': '孙六',
            'gender': 'F',
            'mobile': '13900139005',
            'wechat': 'cr005-fields-01',
            'admission_year': 2026,
            'exam_type': 'GK',
            'candidate_type': 'WL',
            'optional_subjects': 'CH,BI',
            'score': '595',
            'rank': '3100',
            'health_restrictions': '无',
            'order_date': date.today().isoformat(),
            'source_platform': '学业桥',
            'exam_province': 'JS',
            'high_school': '南京市第一中学',
        }

        response = self.client.post('/workflow/api/students/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        # ?????????? StudentListSerializer????????????CR-005 ??????
        # ???????????5.2.5????????????????
        detail = self.client.get(f"/workflow/api/students/{response.data['data']['id']}/")
        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        for key in ('source_platform', 'exam_province', 'high_school'):
            self.assertEqual(detail.data['data'][key], data[key])

        # 防假通过B：ORM 直查落库，不只看序列化层
        student = Student.objects.get(pk=response.data['data']['id'])
        self.assertEqual(student.source_platform, '学业桥')
        self.assertEqual(student.exam_province, 'JS')
        self.assertEqual(student.high_school, '南京市第一中学')

        # 防假通过C：Student.get_cached 字典含 3 键且值正确
        cached = Student.get_cached(student.id)
        self.assertEqual(cached['source_platform'], '学业桥')
        self.assertEqual(cached['exam_province'], 'JS')
        self.assertEqual(cached['high_school'], '南京市第一中学')

    # CR-005 扩②：三字段全部省略 → 创建成功且返回 null（非 ""/缺键）
    def test_create_student_without_cr005_fields_returns_null(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'name': '周七',
            'gender': 'M',
            'mobile': '13900139006',
            'wechat': 'cr005-null-01',
            'admission_year': 2026,
            'exam_type': 'GK',
            'candidate_type': 'LS',
            'optional_subjects': 'PO,GE',
            'score': '580',
            'rank': '3200',
            'health_restrictions': '无',
            'order_date': date.today().isoformat(),
        }

        response = self.client.post('/workflow/api/students/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        # ??????????????????????? null
        detail = self.client.get(f"/workflow/api/students/{response.data['data']['id']}/")
        self.assertEqual(detail.status_code, status.HTTP_200_OK)
        for key in ('source_platform', 'exam_province', 'high_school'):
            self.assertIn(key, detail.data['data'])
            self.assertIsNone(detail.data['data'][key])

        student = Student.objects.get(wechat='cr005-null-01')
        self.assertIsNone(student.source_platform)
        self.assertIsNone(student.exam_province)
        self.assertIsNone(student.high_school)


class StudentListPaginationTest(APITestCase):
    """B3-b-0：服务端分页与 admission_year 过滤"""

    def setUp(self):
        self.consultant = _ensure_user('testcs', 'CS')
        Student.objects.filter(name__startswith='B3B_PAGE_').delete()
        for i in range(1, 6):
            Student.objects.create(
                name=f'B3B_PAGE_{i:02d}', gender='M',
                admission_year=2024 if i <= 3 else 2025,
                exam_type='GK', candidate_type='WL',
                score='600', rank=str(1000 + i),
                consultant=self.consultant, order_date=date.today(),
            )
        Student.clear_list_cache()
        self.client.force_authenticate(user=self.consultant)

    def _get(self, **params):
        return self.client.get('/workflow/api/students/', params)

    def test_page_size_slices_and_count_is_total(self):
        r = self._get(page_size=2)
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        self.assertEqual(len(r.data['data']), 2)
        self.assertEqual(r.data['count'], 5)          # 全量，不是当页
        self.assertTrue(r.data['has_more'])

    def test_page_two_is_disjoint_and_matches_page_one(self):
        p1 = self._get(page_size=2, page=1).data['data']
        p2 = self._get(page_size=2, page=2).data['data']
        self.assertEqual(len(p2), 2)
        self.assertFalse({s['id'] for s in p1} & {s['id'] for s in p2})

    def test_page_beyond_last_returns_empty_with_total(self):
        r = self._get(page_size=2, page=99)
        self.assertEqual(r.status_code, status.HTTP_200_OK)
        self.assertEqual(r.data['data'], [])
        self.assertEqual(r.data['count'], 5)
        self.assertFalse(r.data['has_more'])

    def test_invalid_page_params_return_400(self):
        for params in ({'page_size': 'abc'}, {'page': '0'},
                       {'page': 'x'}, {'page_size': '0'}, {'page_size': '101'}):
            with self.subTest(params=params):
                self.assertEqual(self._get(**params).status_code,
                                 status.HTTP_400_BAD_REQUEST)

    def test_admission_year_filtered_server_side(self):
        r = self._get(admission_year=2025, page_size=20)
        self.assertEqual(r.data['count'], 2)
        self.assertTrue(all(s['admission_year'] == 2025 for s in r.data['data']))
