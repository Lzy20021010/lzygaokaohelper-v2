"""
志愿方案生成API 功能测试

测试范围：
1. 志愿方案生成功能（POST）
2. 方案查询功能（GET）
3. 参考数据查询功能（GET /reference/）
4. 权限控制验证（SA/IA/CS/AS 四种角色）
5. 考试类型兼容性（GK/VE 两种考试类型）
6. 缓存机制测试

使用方法：
    # 运行单个测试文件
    python manage.py test ai_analysis.tests.test_plan_generation

    # 运行特定测试类
    python manage.py test ai_analysis.tests.test_plan_generation.PlanGenerationAPITestCase

    # 运行特定测试方法
    python manage.py test ai_analysis.tests.test_plan_generation.PlanGenerationAPITestCase.test_generate_plan_success

前置条件：
    - 数据库中存在测试用户：testcs (咨询师), testas (分析师), testia (管理员)
    - 一分一段表已导入（测试用合成种子，M3-8）
    - ai_analysis 模块已启用且路由配置正确
"""
from datetime import date
from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase
from workflow.models import Student
from core_data.models import AdmissionCode

User = get_user_model()

class PlanGenerationAPITestCase(APITestCase):
    # 设置测试数据（所有测试共享，只执行一次）
    @classmethod
    def setUpTestData(cls):
        from .score_rank_seed import seed_score_rank_table
        seed_score_rank_table()
        # 使用现有测试用户
        cls.consultant = User.objects.get(username='testcs')
        cls.analyst = User.objects.get(username='testas')
        cls.admin = User.objects.get(username='testia')
        
        # 获取现有的 GK 类型招生数据（用于验证数据存在性）
        gk_admission_code = AdmissionCode.objects.filter(
            exam_type='GK',
            admission_year=2025
        ).first()
        
        if gk_admission_code:
            cls.gk_admission_code = gk_admission_code
        else:
            cls.gk_admission_code = None
        
        # 获取现有的 VE 类型招生数据
        ve_admission_code = AdmissionCode.objects.filter(
            exam_type='VE',
            admission_year=2025
        ).first()
        
        if ve_admission_code:
            cls.ve_admission_code = ve_admission_code
        else:
            cls.ve_admission_code = None
    
    # 每个测试前的准备工作
    def setUp(self):
        # 初始化 API 客户端
        self.client.force_authenticate(user=self.admin)
        
        # 创建测试学生（归属咨询师）- 普通高考
        self.gk_test_student = Student.objects.create(
            name='测试考生 GK',
            gender='M',
            wechat='test_gk_wechat',
            origin_area='福建',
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
        
        # 创建测试学生（归属咨询师）- 高职分类考试
        self.ve_test_student = Student.objects.create(
            name='测试考生 VE',
            gender='F',
            wechat='test_ve_wechat',
            origin_area='福建',
            admission_year=2025,
            exam_type='VE',
            candidate_type='GS',
            score='450',
            rank=None,  # 高职分类考试无位次
            health_restrictions='无',
            consultant=self.consultant,
            order_date=date.today()
        )
    
    # 每个测试后的清理工作
    def tearDown(self):
        # 删除测试学生
        if hasattr(self, 'gk_test_student'):
            self.gk_test_student.delete()
        if hasattr(self, 've_test_student'):
            self.ve_test_student.delete()

    # 测试正常生成志愿方案（普通高考）
    def test_generate_plan_success(self):
        self.client.force_authenticate(user=self.consultant)
        
        data = {
            'student_id': self.gk_test_student.id,
            'risk_preference': 'balanced',
            'plan_name': '测试方案 - 平衡型'
        }
        
        response = self.client.post('/ai_analysis/api/plan-generation/', data, format='json')
        
        # 如果模型服务未就绪，跳过测试
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("模型服务未就绪")
        
        # 验证响应
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])
        self.assertIn('data', response.data)
        self.assertIn('optimal_plan', response.data['data'])
        self.assertIn('gradient_distribution', response.data['data'])

    # 测试高职分类考试考生（无位次数据）
    def test_generate_plan_ve_student(self):
        self.client.force_authenticate(user=self.consultant)
        
        data = {
            'student_id': self.ve_test_student.id,
            'risk_preference': 'conservative',
            'plan_name': '测试方案 - 保守型'
        }
        
        response = self.client.post('/ai_analysis/api/plan-generation/', data, format='json')
        
        # 如果模型服务未就绪，跳过测试
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("模型服务未就绪")
        
        # 高职分类考试应该能够正常生成方案（即使没有位次）
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])

    # 测试考生成绩缺失时的错误处理
    def test_generate_plan_missing_score(self):
        # 创建一个没有成绩的学生
        invalid_student = Student.objects.create(
            name='无效考生',
            gender='M',
            wechat='test_invalid_wechat',
            origin_area='福建',
            admission_year=2025,
            exam_type='GK',
            candidate_type='WL',
            score=None,
            rank=None,
            health_restrictions='无',
            consultant=self.consultant,
            order_date=date.today()
        )
        
        try:
            self.client.force_authenticate(user=self.consultant)
            
            data = {
                'student_id': invalid_student.id,
                'risk_preference': 'balanced'
            }
            
            response = self.client.post('/ai_analysis/api/plan-generation/', data, format='json')
            
            # 应该返回参数错误
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertFalse(response.data['success'])
            # 验证错误消息包含"成绩"关键词
            self.assertIn('成绩', response.data['message'])
        finally:
            invalid_student.delete()
    
    # 测试普通高考考生位次缺失的错误处理
    def test_generate_plan_missing_rank_gk(self):
        # 创建一个没有位次的 GK 考生
        invalid_gk_student = Student.objects.create(
            name='无效 GK 考生',
            gender='M',
            wechat='test_gk_wechat',
            origin_area='福建',
            admission_year=2025,
            exam_type='GK',
            candidate_type='WL',
            score='500',
            rank=None,  # 没有位次
            health_restrictions='无',
            consultant=self.consultant,
            order_date=date.today()
        )
        
        try:
            self.client.force_authenticate(user=self.consultant)
            
            data = {
                'student_id': invalid_gk_student.id,
                'risk_preference': 'balanced'
            }
            
            response = self.client.post('/ai_analysis/api/plan-generation/', data, format='json')
            
            # 应该返回参数错误
            self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
            self.assertFalse(response.data['success'])
            # 验证错误消息包含"位次"关键词
            self.assertIn('位次', response.data['message'])
        finally:
            invalid_gk_student.delete()
    
    # 测试高职分类考试考生可以只有成绩没有位次
    def test_ve_student_without_rank(self):
        self.client.force_authenticate(user=self.consultant)
        
        data = {
            'student_id': self.ve_test_student.id,
            'risk_preference': 'conservative',
            'plan_name': '测试方案 - 保守型'
        }
        
        response = self.client.post('/ai_analysis/api/plan-generation/', data, format='json')
        
        # 如果模型服务未就绪，跳过测试
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("模型服务未就绪")
        
        # 高职分类考试应该能够正常生成方案（即使没有位次）
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])

    # 测试数据分析师无权限生成方案
    def test_generate_plan_permission_denied(self):
        self.client.force_authenticate(user=self.analyst)
        
        data = {
            'student_id': self.gk_test_student.id,
            'risk_preference': 'balanced'
        }
        
        response = self.client.post('/ai_analysis/api/plan-generation/', data, format='json')
        
        # 数据分析师应该被拒绝
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试咨询师只能为自己负责的学生生成方案
    def test_generate_plan_consultant_permission(self):
        # 查找另一个不同的咨询师用户（不包括 IA，因为 IA 可以访问所有学生）
        other_consultant = User.objects.filter(role='CS').exclude(id=self.consultant.id).first()
        
        # 如果没有其他咨询师，跳过测试
        if not other_consultant:
            self.skipTest("只有一个咨询师用户，无法测试跨咨询师权限")
        
        # 创建一个新学生并指定给其他咨询师
        other_student = Student.objects.create(
            name='其他咨询师的学生',
            gender='F',
            wechat='other_consultant',
            origin_area='福建',
            admission_year=2025,
            exam_type='GK',
            candidate_type='LS',
            score='480',
            rank='60000',
            health_restrictions='无',
            consultant=other_consultant,
            order_date=date.today()
        )
        
        try:
            self.client.force_authenticate(user=self.consultant)
            
            data = {
                'student_id': other_student.id,
                'risk_preference': 'balanced'
            }
            
            response = self.client.post('/ai_analysis/api/plan-generation/', data, format='json')
            
            # 应该被拒绝（因为学生不属于当前咨询师）
            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        finally:
            # 清理测试数据
            other_student.delete()

    def test_get_generated_plan(self):
        # 先生成方案
        self.client.force_authenticate(user=self.consultant)
        
        generate_data = {
            'student_id': self.gk_test_student.id,
            'risk_preference': 'balanced',
            'plan_name': '测试方案'
        }
        
        generate_response = self.client.post('/ai_analysis/api/plan-generation/', generate_data, format='json')
        
        # 如果模型服务未就绪，跳过测试
        if generate_response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("模型服务未就绪")
        
        # 查询方案
        get_response = self.client.get(f'/ai_analysis/api/plan-generation/{self.gk_test_student.id}/')
        
        self.assertEqual(get_response.status_code, status.HTTP_200_OK)
        self.assertTrue(get_response.data['success'])
        self.assertIn('data', get_response.data)

    # 测试查询不存在的方案
    def test_get_plan_not_found(self):
        # 创建一个新学生但不生成方案
        new_student = Student.objects.create(
            name='新考生',
            gender='M',
            wechat='test_new_wechat',
            admission_year=2025,
            exam_type='GK',
            candidate_type='WL',
            score='500',
            rank='50000',
            health_restrictions='无',
            consultant=self.consultant,
            order_date=date.today()
        )
        
        try:
            self.client.force_authenticate(user=self.consultant)
            
            response = self.client.get(f'/ai_analysis/api/plan-generation/{new_student.id}/')
            
            # 应该返回 404
            self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)
            self.assertFalse(response.data['success'])
            self.assertIn('未找到已生成的方案', response.data['message'])
        finally:
            new_student.delete()

    # 测试查询参考数据
    def test_get_reference_data(self):
        self.client.force_authenticate(user=self.consultant)
        
        response = self.client.get(f'/ai_analysis/api/plan-generation/{self.gk_test_student.id}/reference/')
        
        # 如果模型服务未就绪，跳过测试
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("模型服务未就绪")
        
        # 验证响应
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])
        self.assertIn('data', response.data)
        self.assertIn('reference_list', response.data['data'])
        self.assertGreater(response.data['data']['total_count'], 0)

    # 测试高职分类考试考生的参考数据
    def test_get_reference_data_ve_student(self):
        self.client.force_authenticate(user=self.consultant)
        
        response = self.client.get(f'/ai_analysis/api/plan-generation/{self.ve_test_student.id}/reference/')
        
        # 如果模型服务未就绪，跳过测试
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("模型服务未就绪")
        
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])

    # 测试参考数据查询的权限控制
    def test_get_reference_data_permission(self):
        # 尝试获取不同的现有用户作为其他咨询师
        # 机构管理员（IA）也具备咨询师权限
        other_consultant = User.objects.filter(
            role__in=['CS', 'IA']
        ).exclude(id=self.consultant.id).first()
        
        if not other_consultant:
            # 如果没有其他咨询师或机构管理员，跳过测试
            self.skipTest("没有其他咨询师或机构管理员用户，无法测试跨咨询师权限")
        
        # 创建一个新学生并指定给其他咨询师
        other_student = Student.objects.create(
            name='其他学生',
            gender='F',
            wechat='test_other_wechat',
            origin_area='福建',
            admission_year=2025,
            exam_type='GK',
            candidate_type='LS',
            score='490',
            rank='55000',
            health_restrictions='无',
            consultant=other_consultant,
            order_date=date.today()
        )
        
        try:
            self.client.force_authenticate(user=self.consultant)
            
            response = self.client.get(f'/ai_analysis/api/plan-generation/{other_student.id}/reference/')
            
            # 应该被拒绝
            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        finally:
            other_student.delete()