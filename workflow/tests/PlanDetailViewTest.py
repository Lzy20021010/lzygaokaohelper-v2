"""
志愿方案详情 API 测试

测试范围：
1. 方案详情查询（GET）- 基于角色的权限控制
2. 方案更新（PUT/PATCH）- 权限验证和数据完整性
3. 方案删除（DELETE）- 权限验证和清理
4. AI 方案解析功能

使用方法：
    python manage.py test workflow.tests.PlanDetailViewTest
"""
from datetime import date
from django.contrib.auth import get_user_model
from rest_framework import status
from rest_framework.test import APITestCase
from ..models import Plan, Student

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

class PlanDetailViewTest(APITestCase):
    # 测试前准备
    def setUp(self):
        # 使用现有用户进行测试
        self.consultant = _ensure_user('testcs', 'CS')
        self.analyst = _ensure_user('testas', 'AS')
        self.admin = _ensure_user('testia', 'IA')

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
            consultant=self.admin,
            order_date=date.today()
        )

        # 创建测试方案
        self.ai_plan = Plan.objects.create(
            student=self.student1,
            name='AI 推荐方案',
            type='AI',
            content={
                'optimal_plan': [
                    {'volunteer_index': 1, 'university_name': '北京大学', 'major_name': '计算机', 'gradient_label': '冲刺'}
                ],
                'gradient_distribution': {'rush': {'count': 1}},
                'total_slots': 1
            },
            is_final=False
        )

        self.final_plan = Plan.objects.create(
            student=self.student1,
            name='最终方案',
            type='SD',
            content={},
            is_final=True
        )

    # 测试后清理
    def tearDown(self):
        Plan.objects.filter(student__in=[self.student1, self.student2]).delete()
        Student.objects.filter(id__in=[self.student1.id, self.student2.id]).delete()
        
        # 清理其他测试中创建的临时学生
        if hasattr(self, 'other_student'):
            Student.objects.filter(id=self.other_student.id).delete()
    
    # 测试咨询师可以查看自己负责学生的方案详情
    def test_consultant_can_view_own_student_plan(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/plans/{self.ai_plan.id}/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['data']['id'], self.ai_plan.id)
        self.assertEqual(response.data['data']['name'], 'AI 推荐方案')

    # 测试咨询师无法查看其他咨询师负责学生的方案详情
    def test_consultant_cannot_view_others_student_plan(self):
        # 查找另一个不同的咨询师用户
        other_consultant = User.objects.filter(role='CS').exclude(id=self.consultant.id).first()
        
        # 如果没有其他咨询师，跳过测试
        if not other_consultant:
            self.skipTest("只有一个咨询师用户，无法测试跨咨询师权限")
        
        # 创建属于其他咨询师的学生
        self.other_student = Student.objects.create(
            name='其他咨询师的学生',
            gender='F',
            mobile='13800138003',
            wechat='test_other_cs2',
            admission_year=2025,
            exam_type='GK',
            candidate_type='WL',
            optional_subjects='CH,BI',
            score='500',
            rank='50000',
            health_restrictions='无',
            consultant=other_consultant,
            order_date=date.today()
        )
        
        # 为该学生创建方案
        other_plan = Plan.objects.create(
            student=self.other_student,
            name='其他学生方案',
            type='CS',
            content={}
        )
        
        try:
            self.client.force_authenticate(user=self.consultant)
            response = self.client.get(f'/workflow/api/plans/{other_plan.id}/')
            
            self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)
        finally:
            other_plan.delete()

    # 测试管理员可以查看任意方案详情
    def test_admin_can_view_any_plan(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.get(f'/workflow/api/plans/{self.ai_plan.id}/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])

    # 测试数据分析师无法查看方案详情
    def test_analyst_cannot_view_plan(self):
        self.client.force_authenticate(user=self.analyst)
        response = self.client.get(f'/workflow/api/plans/{self.ai_plan.id}/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试查询不存在的方案
    def test_nonexistent_plan(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/plans/999999/')

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    # 测试咨询师可以更新自己负责学生的方案
    def test_consultant_can_update_own_student_plan(self):
        self.client.force_authenticate(user=self.consultant)
        data = {
            'name': '更新后的方案名称',
            'type': 'CS',
            'content': {'updated': True},
            'is_final': True
        }

        response = self.client.put(f'/workflow/api/plans/{self.ai_plan.id}/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['message'], '方案更新成功')
        self.assertEqual(response.data['data']['name'], '更新后的方案名称')
        self.assertTrue(response.data['data']['is_final'])

    # 测试咨询师不能更新其他咨询师负责学生的方案
    def test_consultant_cannot_update_others_student_plan(self):
        other_plan = Plan.objects.create(
            student=self.student2,
            name='其他学生方案',
            type='CS',
            content={}
        )

        self.client.force_authenticate(user=self.consultant)
        data = {'name': '尝试更新'}

        response = self.client.put(f'/workflow/api/plans/{other_plan.id}/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试使用 PATCH 方法部分更新方案
    def test_partial_update_with_patch(self):
        self.client.force_authenticate(user=self.consultant)
        data = {'is_final': True}

        response = self.client.patch(f'/workflow/api/plans/{self.ai_plan.id}/', data, format='json')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])
        self.assertTrue(response.data['data']['is_final'])

    # 测试咨询师可以删除自己负责学生的方案
    def test_consultant_can_delete_own_student_plan(self):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.delete(f'/workflow/api/plans/{self.ai_plan.id}/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])
        self.assertEqual(response.data['message'], f'方案 "AI 推荐方案" 删除成功')

        # 验证方案已被删除
        from ..models import Plan
        self.assertFalse(Plan.objects.filter(id=self.ai_plan.id).exists())

    # 测试咨询师不能删除其他咨询师负责学生的方案
    def test_consultant_cannot_delete_others_student_plan(self):
        other_plan = Plan.objects.create(
            student=self.student2,
            name='其他学生方案',
            type='CS',
            content={}
        )

        self.client.force_authenticate(user=self.consultant)
        response = self.client.delete(f'/workflow/api/plans/{other_plan.id}/')

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    # 测试管理员可以删除任意方案
    def test_admin_can_delete_any_plan(self):
        self.client.force_authenticate(user=self.admin)
        response = self.client.delete(f'/workflow/api/plans/{self.ai_plan.id}/')

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(response.data['success'])
    # ================================================================
    # W-11：跨年录取数据匹配（修复 W-8-OC-2 / W-11-OC-2 两层错配）
    # 夹具用虚构年份 2199/2198 与专用代号，与库内真实数据完全隔离；
    # TestCase 事务回滚，零残留。
    # ================================================================

    W11_Y = 2199
    W11_PREV = 2198

    def _w11_university(self, code, name):
        from core_data.models import University
        return University.objects.create(school_code=code, name=name,
                                         governing_body='测试主管部门', region='福建', city='福州')

    def _w11_major(self, name):
        from core_data.models import MajorCatalog
        return MajorCatalog.objects.create(major_code='590101', major_name=name,
                                           major_category='测试大类', sub_category='测试小类')

    def _w11_project(self, year, pc, uni, pname):
        from core_data.models import AdmissionCode
        return AdmissionCode.objects.create(admission_year=year, exam_type='GK',
                                            university=uni, project_code=pc, project_name=pname)

    def _w11_amc(self, ac, ct, mc, major):
        from core_data.models import AdmissionMajorCode
        return AdmissionMajorCode.objects.create(admission_code=ac, candidate_type=ct,
                                                 major_code=mc, major=major)

    def _w11_data(self, amc, lowest, planned='10'):
        from core_data.models import AdmissionData
        return AdmissionData.objects.create(admission_major=amc, planned_enrollment=planned,
                                            lowest_score=lowest)

    def _w11_item(self, pc, full, major_name, ct='WL'):
        return {'volunteer_index': 1, 'admission_code': pc, 'major_code': full,
                'candidate_type': ct, 'university_name': '院校占位', 'major_name': major_name,
                'gradient_label': '稳'}

    def _w11_plan(self, tag, items):
        student = Student.objects.create(
            name=f'W11考生{tag}', gender='M', mobile='13800139111',
            wechat=f'w11-{tag}', admission_year=self.W11_Y, exam_type='GK',
            candidate_type='WL', optional_subjects='CH,BI', score='500', rank='50000',
            health_restrictions='无', consultant=self.consultant, order_date=date.today())
        return Plan.objects.create(student=student, name=f'W11方案{tag}', type='AI',
                                   content={'optimal_plan': items, 'total_slots': len(items)})

    def _w11_detail_entry(self, plan):
        self.client.force_authenticate(user=self.consultant)
        response = self.client.get(f'/workflow/api/plans/{plan.id}/',
                                   HTTP_HOST='www.lzygaokaohelper.com')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        return response.data['data']['admission_detail'][0]

    # 用例1：查询数护栏（方案1 + student.consultant权限比较1 + 明细块3 = 5；判据≤5）
    # 追加同键志愿后仍 5 次 => 查询数与条数无关（防 N+1 回归）
    def test_w11_detail_query_count_guard(self):
        uni = self._w11_university('99001', 'W11正常大学')
        major = self._w11_major('软件工程')
        m_y = self._w11_amc(self._w11_project(self.W11_Y, '8888', uni, 'W11正常大学'), 'WL', '003', major)
        self._w11_data(m_y, '520')
        m_p = self._w11_amc(self._w11_project(self.W11_PREV, '7777', uni, 'W11正常大学'), 'WL', '007', major)
        self._w11_data(m_p, '460')
        plan = self._w11_plan('guard', [self._w11_item('8888', '8888003', '软件工程')])

        self.client.force_authenticate(user=self.consultant)
        with self.assertNumQueries(5):  # 方案1+student.consultant惰性1+明细块3=5，判据≤5
            response = self.client.get(f'/workflow/api/plans/{plan.id}/',
                                       HTTP_HOST='www.lzygaokaohelper.com')
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        entry = response.data['data']['admission_detail'][0]
        self.assertEqual(entry['current']['lowest_score'], '520')
        self.assertEqual(entry['previous']['lowest_score'], '460')

        plan.content['optimal_plan'] += [self._w11_item('8888', '8888003', '软件工程'),
                                         self._w11_item('8888', '8888003', '软件工程')]
        plan.content['total_slots'] = 3
        plan.save()
        self.client.force_authenticate(user=self.consultant)
        with self.assertNumQueries(5):  # 方案1+student.consultant惰性1+明细块3=5，判据≤5
            response = self.client.get(f'/workflow/api/plans/{plan.id}/',
                                       HTTP_HOST='www.lzygaokaohelper.com')
        self.assertEqual(len(response.data['data']['admission_detail']), 3)

    # 用例2：同代号不同院校（第一层回归，4018 缺陷形态）—— previous 必须 null，不得取他校分数
    def test_w11_same_project_code_different_university_previous_null(self):
        uni_a = self._w11_university('99002', 'W11甲大学')
        uni_b = self._w11_university('99003', 'W11乙大学')
        major = self._w11_major('电子商务')
        m_y = self._w11_amc(self._w11_project(self.W11_Y, '9999', uni_a, 'W11甲大学'), 'WL', '001', major)
        self._w11_data(m_y, '500')
        m_p = self._w11_amc(self._w11_project(self.W11_PREV, '9999', uni_b, 'W11乙大学'), 'WL', '001', major)
        self._w11_data(m_p, '400')
        entry = self._w11_detail_entry(self._w11_plan('c2', [self._w11_item('9999', '9999001', '电子商务')]))
        self.assertTrue(entry['matched'])
        self.assertEqual(entry['current']['lowest_score'], '500')
        self.assertIsNone(entry['previous'])
        self.assertEqual(entry['university']['name'], 'W11甲大学')

    # 用例3：同院校同专业码但专业不同（第二层回归，最重要）+ 更名场景附加断言
    def test_w11_same_university_same_code_different_major_previous_null(self):
        uni = self._w11_university('99004', '新名大学')
        ac_y = self._w11_project(self.W11_Y, '6666', uni, '新名大学')
        ac_p = self._w11_project(self.W11_PREV, '6666', uni, '旧名大学')  # 更名场景：Y-1 快照为旧名
        m_y = self._w11_amc(ac_y, 'WL', '001', self._w11_major('电子商务'))
        self._w11_data(m_y, '510')
        m_p = self._w11_amc(ac_p, 'WL', '001', self._w11_major('市场营销'))
        self._w11_data(m_p, '480')
        entry = self._w11_detail_entry(self._w11_plan('c3', [self._w11_item('6666', '6666001', '电子商务')]))
        self.assertEqual(entry['current']['lowest_score'], '510')
        self.assertIsNone(entry['previous'])  # 不得把市场营销的 480 当电子商务前一年
        self.assertEqual(entry['university']['name'], '新名大学')  # 展示取当前名，非 Y-1 旧名快照

    # 用例4：同院校同专业名但项目后缀不同（后缀必须参与匹配）—— 不得跨项目顶替
    def test_w11_same_major_name_different_suffix_previous_null(self):
        uni = self._w11_university('99005', 'W11丁大学')
        ac_y = self._w11_project(self.W11_Y, '5555', uni, 'W11丁大学（中外合作）')
        ac_p = self._w11_project(self.W11_PREV, '5555', uni, 'W11丁大学')
        major = self._w11_major('机械设计与制造')
        m_y = self._w11_amc(ac_y, 'WL', '001', major)
        self._w11_data(m_y, '430')
        m_p = self._w11_amc(ac_p, 'WL', '001', major)
        self._w11_data(m_p, '500')
        entry = self._w11_detail_entry(self._w11_plan('c4', [self._w11_item('5555', '5555001', '机械设计与制造')]))
        self.assertEqual(entry['current']['lowest_score'], '430')
        self.assertIsNone(entry['previous'])  # 中外合作不得取普通类的 500

    # 用例5：正常跨年命中（代号变、专业码重排均不影响）—— 正向防过度弃权
    def test_w11_cross_year_same_university_suffix_major_name_matches(self):
        uni = self._w11_university('99006', 'W11戊大学')
        ac_y = self._w11_project(self.W11_Y, '8888', uni, 'W11戊大学')
        ac_p = self._w11_project(self.W11_PREV, '7777', uni, 'W11戊大学')
        major = self._w11_major('软件工程')
        m_y = self._w11_amc(ac_y, 'WL', '003', major)
        self._w11_data(m_y, '520')
        m_p = self._w11_amc(ac_p, 'WL', '007', major)
        self._w11_data(m_p, '460')
        entry = self._w11_detail_entry(self._w11_plan('c5', [self._w11_item('8888', '8888003', '软件工程')]))
        self.assertTrue(entry['matched'])
        self.assertEqual(entry['current']['lowest_score'], '520')
        self.assertIsNotNone(entry['previous'])
        self.assertEqual(entry['previous']['lowest_score'], '460')
        self.assertEqual(entry['previous']['year'], self.W11_PREV)
        self.assertEqual(entry['admission_code'], '8888')  # 当年代号不变
    # ================================================================
    # W-12：跨年匹配键纳入地市级招生单元（修 W-11-OC-4 分市错配）
    # ================================================================

    def _w12_amc_region(self, amc, region):
        amc.target_region = region
        amc.save()
        return amc

    # 用例1：分市命中——当年福州(不含平潭) mc002/455；上年同市 mc001/450，
    # 旧四键会同码消歧误取上年 mc002=龙岩(490)；W-12 五键必须取到福州 450
    def test_w12_region_keyed_previous_match(self):
        uni = self._w11_university('99007', 'W12邮政学院')
        major = self._w11_major('邮政快递运营管理')
        ac_y = self._w11_project(self.W11_Y, '4321', uni, 'W12邮政学院')
        ac_p = self._w11_project(self.W11_PREV, '1234', uni, 'W12邮政学院')
        m_y_fz = self._w12_amc_region(self._w11_amc(ac_y, 'WL', '002', major), '福州（不含平潭）')
        self._w11_data(m_y_fz, '455')
        m_y_ly = self._w12_amc_region(self._w11_amc(ac_y, 'WL', '003', major), '龙岩')
        self._w11_data(m_y_ly, '494')
        m_p_fz = self._w12_amc_region(self._w11_amc(ac_p, 'WL', '001', major), '福州')
        self._w11_data(m_p_fz, '450')
        m_p_ly = self._w12_amc_region(self._w11_amc(ac_p, 'WL', '002', major), '龙岩')
        self._w11_data(m_p_ly, '490')

        entry = self._w11_detail_entry(self._w11_plan('w12a', [self._w11_item('4321', '4321002', '邮政快递运营管理')]))
        self.assertEqual(entry['current']['lowest_score'], '455')
        self.assertIsNotNone(entry['previous'])
        self.assertEqual(entry['previous']['lowest_score'], '450')          # 福州的，不得是龙岩 490
        self.assertIn('福州', entry['previous']['target_region'])
        self.assertEqual(entry['target_region'], '福州（不含平潭）')          # 当年原始值不被归一化

    # 用例2：地市无匹配即弃权——当年泉州 LS；上年同专业 LS 只有龙岩(425)
    def test_w12_region_mismatch_yields_null(self):
        uni = self._w11_university('99008', 'W12邮电二院')
        major = self._w11_major('邮政快递运营管理')
        ac_y = self._w11_project(self.W11_Y, '4322', uni, 'W12邮电二院')
        ac_p = self._w11_project(self.W11_PREV, '4322', uni, 'W12邮电二院')
        m_y = self._w12_amc_region(self._w11_amc(ac_y, 'LS', '001', major), '泉州')
        self._w11_data(m_y, '505')
        m_p = self._w12_amc_region(self._w11_amc(ac_p, 'LS', '001', major), '龙岩')
        self._w11_data(m_p, '425')

        entry = self._w11_detail_entry(self._w11_plan('w12b', [self._w11_item('4322', '4322001', '邮政快递运营管理', ct='LS')]))
        self.assertEqual(entry['current']['lowest_score'], '505')
        self.assertIsNone(entry['previous'])          # 旧四键会张冠李戴取 425

    # 用例3：previous 键集合含 target_region（9 键），current 同步透出
    def test_w12_previous_has_target_region(self):
        uni = self._w11_university('99009', 'W12地市区')
        major = self._w11_major('软件工程')
        ac_y = self._w11_project(self.W11_Y, '4323', uni, 'W12地市区')
        ac_p = self._w11_project(self.W11_PREV, '4323', uni, 'W12地市区')
        m_y = self._w12_amc_region(self._w11_amc(ac_y, 'WL', '001', major), '三明')
        self._w11_data(m_y, '512')
        m_p = self._w12_amc_region(self._w11_amc(ac_p, 'WL', '001', major), '三明')
        self._w11_data(m_p, '500')

        entry = self._w11_detail_entry(self._w11_plan('w12c', [self._w11_item('4323', '4323001', '软件工程')]))
        expected_keys = {'year', 'target_region', 'planned_enrollment', 'highest_score',
                         'lowest_score', 'average_score', 'admission_rank', 'tuition_fee', 'remarks'}
        self.assertEqual(set(entry['previous'].keys()), expected_keys)
        self.assertEqual(entry['previous']['target_region'], '三明')
        self.assertEqual(entry['current']['target_region'], '三明')
