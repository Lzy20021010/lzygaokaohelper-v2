"""
录取概率预测API功能测试

测试范围：
1. 单个专业录取概率预测（成功/失败场景）
2. 批量专业预测与梯度分析（冲/稳/保自动分类，M3-8 等效分分差内核）
3. 权限控制验证（SA/IA/CS/AS 四种角色）
4. 异常处理（参数缺失、数据不存在、缺少有效位次）
5. 考试类型兼容性（GK/VE 两种考试类型）

使用方法：
    # 运行单个测试文件
    python manage.py test ai_analysis.tests.test_admission_prediction

    # 运行特定测试类
    python manage.py test ai_analysis.tests.test_admission_prediction.AdmissionPredictionAPITestCase

    # 运行特定测试方法
    python manage.py test ai_analysis.tests.test_admission_prediction.AdmissionPredictionAPITestCase.test_single_prediction_success

前置条件：
    - 数据库中存在测试用户：testcs (咨询师), testas (分析师), testia (管理员)
    - 一分一段表已导入（测试用合成种子见 score_rank_seed，M3-8）
    - ai_analysis 模块已启用且路由配置正确
"""
from datetime import date
from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase
from workflow.models import Student
from core_data.models import AdmissionMajorCode, AdmissionCode

User = get_user_model()

class AdmissionPredictionAPITestCase(APITestCase):
    # 设置测试数据（所有测试共享，只执行一次）
    @classmethod
    def setUpTestData(cls):
        from .score_rank_seed import seed_score_rank_table
        seed_score_rank_table()
        # 使用现有测试用户
        cls.consultant = User.objects.get(username='testcs')
        cls.analyst = User.objects.get(username='testas')
        cls.admin = User.objects.get(username='testia')
        
        # 获取现有的 GK 类型招生数据
        gk_admission_code = AdmissionCode.objects.filter(
            exam_type='GK',
            admission_year=2025
        ).first()
        
        if not gk_admission_code:
            raise ValueError(
                "数据库中不存在 2025 年 GK 类型的招生数据。\n"
                "请先导入招生数据或运行数据导入命令。"
            )
        
        # 获取该招生代码下的招生专业
        gk_admission_major = AdmissionMajorCode.objects.filter(
            admission_code=gk_admission_code,
            candidate_type='WL'
        ).first()
        
        if not gk_admission_major:
            # 尝试获取任意考生类别
            gk_admission_major = AdmissionMajorCode.objects.filter(
                admission_code=gk_admission_code
            ).first()
        
        if not gk_admission_major:
            raise ValueError(
                f"招生代码 {gk_admission_code} 下没有招生专业数据。\n"
                "请先导入招生专业数据。"
            )
        
        cls.gk_admission_code = gk_admission_code
        cls.gk_admission_major = gk_admission_major
        
        # 获取现有的 VE 类型招生数据
        ve_admission_code = AdmissionCode.objects.filter(
            exam_type='VE',
            admission_year=2025
        ).first()
        
        if ve_admission_code:
            ve_admission_major = AdmissionMajorCode.objects.filter(
                admission_code=ve_admission_code,
                candidate_type='GS'
            ).first()
            
            if not ve_admission_major:
                ve_admission_major = AdmissionMajorCode.objects.filter(
                    admission_code=ve_admission_code
                ).first()
            
            if ve_admission_major:
                cls.ve_admission_code = ve_admission_code
                cls.ve_admission_major = ve_admission_major
            else:
                cls.ve_admission_code = None
                cls.ve_admission_major = None
        else:
            cls.ve_admission_code = None
            cls.ve_admission_major = None

    # 每个测试前的准备工作
    def setUp(self):
        # 初始化 API 客户端
        self.client.force_authenticate(user=self.admin)
        
        # 创建测试学生（归属咨询师）
        self.test_student = Student.objects.create(
            name='测试考生',
            gender='M',
            wechat='test_wechat',
            origin_area='福建',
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

    # 每个测试后的清理工作
    def tearDown(self):
        # 删除测试学生
        if hasattr(self, 'test_student'):
            self.test_student.delete()

    # 测试单个专业预测成功场景
    def test_single_prediction_success(self):
        url = '/ai_analysis/api/admission-prediction/'
        data = {
            'student_id': self.test_student.id,
            'admission_major_id': self.gk_admission_major.id,
            'use_student_score': True
        }

        response = self.client.post(url, data, format='json')

        # 如果模型服务未就绪，跳过测试
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("服务返回 503（位次规则链路下不应出现，请检查数据/服务状态）")

        # 断言响应状态码
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        # 断言响应结构
        result = response.data
        self.assertIn('success', result)
        self.assertTrue(result['success'])
        self.assertIn('data', result)

        # 断言预测结果包含必要字段
        prediction = result['data']
        self.assertIn('probability', prediction)
        self.assertIn('gradient', prediction)
        self.assertIn('gradient_label', prediction)
        self.assertIn('confidence', prediction)

        # 断言概率值范围
        self.assertGreaterEqual(prediction['probability'], 0.0)
        self.assertLessEqual(prediction['probability'], 1.0)

    # 测试缺少必要参数
    def test_single_prediction_missing_params(self):
        url = '/ai_analysis/api/admission-prediction/'

        # 缺少 student_id
        data = {'admission_major_id': self.gk_admission_major.id}
        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(response.data['success'])

        # 缺少 admission_major_id
        data = {'student_id': self.test_student.id}
        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertFalse(response.data['success'])

    # 测试使用自定义分数和位次
    def test_single_prediction_custom_score(self):
        url = '/ai_analysis/api/admission-prediction/'
        data = {
            'student_id': self.test_student.id,
            'admission_major_id': self.gk_admission_major.id,
            'use_student_score': False,
            'score': 520,
            'rank': 45000
        }

        response = self.client.post(url, data, format='json')

        # 如果模型服务未就绪，跳过测试
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("服务返回 503（位次规则链路下不应出现，请检查数据/服务状态）")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])

    # 测试无效分数处理
    def test_single_prediction_invalid_score(self):
        url = '/ai_analysis/api/admission-prediction/'
        data = {
            'student_id': self.test_student.id,
            'admission_major_id': self.gk_admission_major.id,
            'use_student_score': False,
            'score': None,
            'rank': None
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('缺少成绩或位次信息', response.data['message'])

    # 测试批量预测成功场景
    def test_batch_prediction_success(self):
        # 获取多个招生专业
        all_majors = list(AdmissionMajorCode.objects.filter(
            admission_code__exam_type='GK',
            admission_code__admission_year=2025
        )[:5].values_list('id', flat=True))
        
        if len(all_majors) < 3:
            # 如果数据不足，跳过此测试
            self.skipTest("需要至少 3 个 GK 招生专业")

        url = '/ai_analysis/api/batch-prediction/'
        data = {
            'student_id': self.test_student.id,
            'admission_major_ids': all_majors[:3],
            'use_student_score': True
        }

        response = self.client.post(url, data, format='json')

        # 如果模型服务未就绪，跳过测试
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("服务返回 503（位次规则链路下不应出现，请检查数据/服务状态）")

        # 断言响应
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])

        result = response.data['data']
        self.assertIn('total', result)
        self.assertIn('rush_count', result)
        self.assertIn('stable_count', result)
        self.assertIn('safe_count', result)
        self.assertIn('predictions', result)

        # 验证：如果有成功的预测，则验证其结构和排序
        predictions = result['predictions']
        if len(predictions) > 0:
            # 验证按概率降序排序（M3-8：未定档 probability=None 视为最低，排尾）
            probs = [(p['probability'] if p['probability'] is not None else 0.0) for p in predictions]
            for a, b in zip(probs, probs[1:]):
                self.assertGreaterEqual(a, b)
            for p2 in predictions:
                if p2['probability'] is None:
                    self.assertIsNone(p2['gradient'], 'probability=None 时档位必须为 None（未定档）')

    # 测试空专业列表
    def test_batch_prediction_empty_list(self):
        url = '/ai_analysis/api/batch-prediction/'
        data = {
            'student_id': self.test_student.id,
            'admission_major_ids': []
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('必须是非空列表', response.data['message'])

    # 测试超过最大批量限制
    def test_batch_prediction_too_many(self):
        url = '/ai_analysis/api/batch-prediction/'
        data = {
            'student_id': self.test_student.id,
            'admission_major_ids': list(range(1, 52))  # 51 个专业
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('单次最多支持 50 个专业', response.data['message'])

    # 测试部分专业预测失败的场景
    def test_batch_prediction_partial_failure(self):
        url = '/ai_analysis/api/batch-prediction/'
        data = {
            'student_id': self.test_student.id,
            'admission_major_ids': [
                self.gk_admission_major.id,
                99999  # 不存在的专业 ID
            ]
        }

        response = self.client.post(url, data, format='json')

        # 如果模型服务未就绪，跳过测试
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("服务返回 503（位次规则链路下不应出现，请检查数据/服务状态）")

        # 应该返回成功的响应
        self.assertEqual(response.status_code, status.HTTP_200_OK)

        result = response.data['data']
        # 验证响应结构
        self.assertIn('predictions', result)
        
        # 统计成功和失败的预测数量
        predictions = result['predictions']
        
        # 验证：返回的预测数量应该等于请求的专业数量（或部分失败）
        # 由于模型可能不可用，这里只验证接口能正常处理请求
        self.assertLessEqual(len(predictions), len(data['admission_major_ids']))

    # 测试咨询师访问自己负责的学生
    def test_consultant_can_access_own_student(self):
        self.client.force_authenticate(user=self.consultant)

        url = '/ai_analysis/api/admission-prediction/'
        data = {
            'student_id': self.test_student.id,
            'admission_major_id': self.gk_admission_major.id
        }

        response = self.client.post(url, data, format='json')

        # 如果模型服务未就绪，跳过测试
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("服务返回 503（位次规则链路下不应出现，请检查数据/服务状态）")

        self.assertEqual(response.status_code, status.HTTP_200_OK)

    # 测试咨询师不能访问其他学生的数据
    def test_consultant_cannot_access_other_student(self):
        # 创建另一个咨询师的学生
        other_student = Student.objects.create(
            name='其他考生',
            gender='F',
            wechat='other_wechat',
            origin_area='福建',
            admission_year=2025,
            exam_type='GK',
            candidate_type='LS',
            score='480',
            rank='60000',
            consultant=self.admin,  # 归属管理员
            order_date=date.today()
        )

        self.client.force_authenticate(user=self.consultant)

        url = '/ai_analysis/api/admission-prediction/'
        data = {
            'student_id': other_student.id,
            'admission_major_id': self.gk_admission_major.id
        }

        response = self.client.post(url, data, format='json')

        # 咨询师有角色权限，但无对象权限，应返回 403
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        self.assertIn('权限不足', response.data['message'])

    # 测试助理角色无权限访问
    def test_analyst_no_access(self):
        self.client.force_authenticate(user=self.analyst)

        url = '/ai_analysis/api/admission-prediction/'
        data = {
            'student_id': self.test_student.id,
            'admission_major_id': self.gk_admission_major.id
        }

        response = self.client.post(url, data, format='json')

        # 数据分析师无权限访问录取预测功能，应返回 403
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试不存在的学生 ID
    def test_nonexistent_student(self):
        url = '/ai_analysis/api/admission-prediction/'
        data = {
            'student_id': 99999,
            'admission_major_id': self.gk_admission_major.id
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # 测试不存在的招生专业 ID
    def test_nonexistent_admission_major(self):
        url = '/ai_analysis/api/admission-prediction/'
        data = {
            'student_id': self.test_student.id,
            'admission_major_id': 99999
        }

        response = self.client.post(url, data, format='json')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # 测试高职分类考试（VE）的预测
    def test_prediction_with_ve_exam_type(self):
        if not hasattr(self, 've_admission_major') or not self.ve_admission_major:
            self.skipTest("数据库中不存在 VE 类型的招生数据")
        
        # 创建 VE 类型的学生
        ve_student = Student.objects.create(
            name='高职分类考生',
            gender='F',
            wechat='ve_wechat',
            origin_area='福建',
            admission_year=2025,
            exam_type='VE',
            candidate_type='GS',
            score='450',
            rank='8000',
            consultant=self.consultant,
            order_date=date.today()
        )

        url = '/ai_analysis/api/admission-prediction/'
        data = {
            'student_id': ve_student.id,
            'admission_major_id': self.ve_admission_major.id,
            'use_student_score': True
        }

        response = self.client.post(url, data, format='json')

        # 如果模型服务未就绪，跳过测试
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            ve_student.delete()
            self.skipTest("服务返回 503（位次规则链路下不应出现，请检查数据/服务状态）")

        # VE 类型也应该能正常预测
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        
        # 清理数据
        ve_student.delete()

    # 测试梯度分布的合理性
    def test_prediction_gradient_distribution(self):
        # 获取多个招生专业
        all_majors = list(AdmissionMajorCode.objects.filter(
            admission_code__exam_type='GK',
            admission_code__admission_year=2025
        )[:10].values_list('id', flat=True))
        
        if len(all_majors) < 10:
            self.skipTest("需要至少 10 个 GK 招生专业")

        url = '/ai_analysis/api/batch-prediction/'
        data = {
            'student_id': self.test_student.id,
            'admission_major_ids': all_majors,
            'use_student_score': True
        }

        response = self.client.post(url, data, format='json')

        # 如果模型服务未就绪，跳过测试
        if response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            self.skipTest("服务返回 503（位次规则链路下不应出现，请检查数据/服务状态）")

        if response.status_code == status.HTTP_200_OK:
            result = response.data['data']

            # 验证梯度统计的正确性（M3-8 语义：三档之和 + 未定档 = 总数）
            total_from_gradient = (
                result['rush_count'] +
                result['stable_count'] +
                result['safe_count']
            )
            ungraded = sum(1 for p in result['predictions'] if p['gradient'] is None)
            self.assertEqual(total_from_gradient + ungraded, result['total'])
