from django.contrib import admin
from django.test import TestCase
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from core_data.admin import ScoreRankTableAdmin
from core_data.models import AdmissionCode, ScoreRankTable, University
from core_data.resources import ScoreRankTableResource
from user_role.models import SystemUser


class AdminAccessTest(TestCase):
    """BE-W21-42：Admin 页面 session 可达性 + ScoreRankTable 注册与导入校验。"""

    @classmethod
    def setUpTestData(cls):
        cls.staff = SystemUser.objects.create_user(
            username='admin_probe', password='probe-pass-42', role='IA',
        )
        cls.token = Token.objects.create(user=cls.staff)
        cls.university = University.objects.create(
            school_code='10001',
            name='探针大学',
            governing_body='教育部',
            region='福建',
            city='福州',
        )
        cls.admission_code = AdmissionCode.objects.create(
            admission_year=2026,
            exam_type='GK',
            university=cls.university,
            project_code='0001',
            project_name='探针项目',
        )

    def _urls(self):
        return {
            'unified': '/core_data/api/unified_university_api/',
            'codes': '/core_data/api/admission-codes/?admission_year=2026&exam_type=GK',
            'candidate': '/core_data/api/candidate-types/?admission_code_id=%d' % self.admission_code.id,
        }

    def test_session_login_reaches_admin_apis(self):
        self.client.force_login(self.staff)
        urls = self._urls()

        unified = self.client.get(urls['unified'])
        self.assertEqual(unified.status_code, 200)
        body = unified.json()
        self.assertIn('universities', body)
        self.assertIn('regions', body)
        self.assertIn('levels', body)

        codes = self.client.get(urls['codes'])
        self.assertEqual(codes.status_code, 200)
        self.assertIsInstance(codes.json(), list)

        candidate = self.client.get(urls['candidate'])
        self.assertEqual(candidate.status_code, 200)
        self.assertIn('choices', candidate.json())

        # J5：注册与导入校验
        self.assertIn(ScoreRankTable, admin.site._registry)
        admin_obj = admin.site._registry[ScoreRankTable]
        self.assertIsInstance(admin_obj, ScoreRankTableAdmin)
        self.assertIs(admin_obj.resource_classes[0], ScoreRankTableResource)
        self.assertEqual(admin_obj.import_permission_codename, 'core_data.change_scoreranktable')

        resource = ScoreRankTableResource()
        # 省份口径（BE-W22-05 起）：中文省份名规范化为缩略名，非福建／江苏一律拒绝
        with self.assertRaises(ValueError):
            resource.before_import_row({'province': '火星', 'count': 1})
        normalized = resource.before_import_row({'province': '福建', 'count': 1})
        self.assertEqual(normalized['province'], 'FJ')
        # 本分数段人数必填（BE-W22-07B 起）
        with self.assertRaises(ValueError):
            resource.before_import_row({'province': 'FJ'})

    def test_unauthenticated_still_403(self):
        for url in self._urls().values():
            self.assertEqual(self.client.get(url).status_code, 403)

    def test_bearer_token_reaches_admin_apis(self):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer %s' % self.token.key)
        for url in self._urls().values():
            self.assertEqual(client.get(url).status_code, 200)
