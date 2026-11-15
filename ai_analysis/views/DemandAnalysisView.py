from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from workflow.models import Student, StudentProfile
from .BaseAIAnalysisView import BaseAIAnalysisView
from ..serializers.DemandAnalysisSerializer import DemandAnalysisRequestSerializer, DemandAnalysisResponseSerializer
from ..services.DemandAnalysisDispatcher import DemandAnalysisDispatcher
from ..permissions import AIAnalysisAccessPermission, IsConsultantOrAdmin
import logging
from common.utils.CacheManager import CacheManager

logger = logging.getLogger(__name__)

class DemandAnalysisView(BaseAIAnalysisView, APIView):
    """
    需求量化分析 API
    
    功能：
    - POST /api/demand-analysis/ - 分析考生需求文本
    - GET /api/demand-analysis/{student_id}/ - 获取考生的需求分析结果
    
    策略：
    - 优先使用 Qwen API（语义理解能力强）
    - 保底使用规则引擎（纯关键词匹配）
    """
    permission_classes = [AIAnalysisAccessPermission, IsConsultantOrAdmin]
    
    def post(self, request):
        """
        执行需求分析
        
        Request Body:
        {
            "student_id": 1,
            "text": "我是 2025 年考生，想报计算机专业，希望在杭州就业，学费低一些",
            "admission_year": 2025  // 可选，不填则自动识别
        }
        
        Response:
        {
            "success": true,
            "message": "需求分析完成",
            "data": {
                "major_preference": [...],
                "region_preference": [...],
                ...
            },
            "strategy": "qwen",  // 使用的分析策略
            "duration": 1.23     // 耗时（秒）
        }
        """
        logger.info("收到需求分析请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request)
        })

        # 验证请求数据
        serializer = DemandAnalysisRequestSerializer(data=request.data)
        if not serializer.is_valid():
            logger.warning("请求参数验证失败", extra={
                'errors': serializer.errors,
                'request_data': request.data
            })
            return Response({
                'success': False,
                'message': '参数验证失败',
                'errors': serializer.errors
            }, status=status.HTTP_400_BAD_REQUEST)
        
        student_id = serializer.validated_data['student_id']
        text = serializer.validated_data['text']
        admission_year = serializer.validated_data.get('admission_year')
        batch = serializer.validated_data.get('batch') or 'JC'
        force = bool(serializer.validated_data.get('force', False))
        
        logger.debug("开始处理需求分析", extra={
            'student_id': student_id,
            'text_length': len(text),
            'text_preview': text[:50],
            'admission_year': admission_year
        })

        try:
            student = get_object_or_404(Student, pk=student_id)
            
            # 权限检查
            if not self._check_student_permission(request, student):
                logger.warning("权限不足", extra={
                    'user_id': request.user.id,
                    'student_id': student_id,
                    'attempted_action': 'demand_analysis'
                })
                return Response({
                    'success': False,
                    'message': '权限不足：只能为自己负责的考生执行分析'
                }, status=status.HTTP_403_FORBIDDEN)
            
            logger.info("权限检查通过，准备执行需求分析", extra={
                'student_id': student_id,
                'user_id': request.user.id
            })


            # 重新执行分析属于需求变化场景，先让一键填报结果缓存失效
            CacheManager.invalidate_plan_cache(student_id, 'demand_analysis_rerun')
            if force:
                # 与报告侧 force 同口径：主动重跑必须绕过需求分析结果缓存
                CacheManager.invalidate_demand_cache(student_id, 'force_rerun')
            # 使用混合策略调度器进行分析
            dispatcher = DemandAnalysisDispatcher()
            result = dispatcher.analyze(student_id, text, admission_year, batch, force=force)
            
            logger.info("需求分析完成", extra={
                'student_id': student_id,
                'strategy_used': result['metadata']['src'],
                'analysis_duration': getattr(dispatcher, '_last_duration', None),
                'result_has_preferences': bool(result.get('preferences'))
            })
            
            # 序列化响应数据
            response_serializer = DemandAnalysisResponseSerializer(result)
            
            return Response({
                'success': True,
                'message': '需求分析完成',
                'data': response_serializer.data,
                'dropped': result.get('dropped') or [],
                'catalog_unverified': bool(result.get('catalog_unverified')),
                'strategy': result['metadata']['src'],
                'duration': getattr(dispatcher, '_last_duration', None)
            }, status=status.HTTP_200_OK)
            
        except Student.DoesNotExist:
            logger.warning("考生不存在", extra={'student_id': student_id})
            return Response({
                'success': False,
                'message': '考生不存在'
            }, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.exception("需求分析过程发生未预期异常", extra={
                'student_id': student_id,
                'error_type': type(e).__name__,
                'error_message': str(e)
            })
            return Response({
                'success': False,
                'message': f'分析失败：{str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)
    
    def get(self, request, student_id=None):
        """
        获取考生的需求分析结果
        
        URL:
        - /api/demand-analysis/1/  (从 URL 获取 student_id)
        - /api/demand-analysis/?student_id=1  (从查询参数获取)
        
        Response:
        {
            "success": true,
            "data": {
                "raw_demand": "原始需求文本",
                "preferences": {...}
            }
        }
        """
        logger.info("收到获取需求分析结果请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'query_params': dict(request.query_params)
        })

        # 优先使用 URL 中的 student_id，如果没有则从 query 参数获取
        if student_id is None:
            student_id = request.query_params.get('student_id')
            if not student_id:
                logger.warning("缺少学生 ID 参数", extra={'query_params': dict(request.query_params)})
                return Response({
                    'success': False,
                    'message': '缺少学生 ID 参数'
                }, status=status.HTTP_400_BAD_REQUEST)
        
        logger.debug("开始查询学生档案", extra={'student_id': student_id})

        student = get_object_or_404(Student, pk=int(student_id))
        
        # 权限检查
        if not self._check_student_permission(request, student):
            logger.warning("权限不足，无法查看考生分析结果", extra={
                'user_id': request.user.id,
                'student_id': student_id,
                'attempted_action': 'view_analysis_result'
            })
            return Response({
                'success': False,
                'message': '权限不足：只能查看自己负责的考生分析结果'
            }, status=status.HTTP_403_FORBIDDEN)
        
        logger.info("权限检查通过，准备获取需求分析结果", extra={
            'student_id': student_id,
            'user_id': request.user.id
        })

        try:
            profile = student.profile
            
            # 构建响应数据
            response_data = {
                'raw_demand': profile.raw_demand,
                'preferences': profile.preferences
            }
            
            # 如果有元数据，添加分析策略信息
            if hasattr(profile, 'preferences') and profile.preferences:
                prefs = profile.preferences
                if 'metadata' in prefs:
                    response_data['last_analysis'] = {
                        'time': prefs['metadata'].get('time'),
                        'strategy': prefs['metadata'].get('src'),
                        'model': prefs['metadata'].get('model'),
                        'admission_year': prefs['metadata'].get('admission_year'),
                        'batch': prefs['metadata'].get('batch')
                    }
            
            logger.info("成功返回需求分析结果", extra={
                'student_id': student_id,
                'has_raw_demand': bool(profile.raw_demand),
                'has_preferences': bool(profile.preferences)
            })
            
            return Response({
                'success': True,
                'data': response_data
            })
            
        except StudentProfile.DoesNotExist:
            logger.warning("考生档案不存在", extra={'student_id': student_id})
            return Response({
                'success': False,
                'message': '暂无分析记录'
            }, status=status.HTTP_404_NOT_FOUND)

    # 检查对学生的访问权限
    def _check_student_permission(self, request, student):
        user = request.user
        
        logger.debug("执行学生对象权限检查", extra={
            'user_id': user.id,
            'user_role': getattr(user, 'role', None),
            'student_id': student.id,
            'student_consultant': getattr(student.consultant, 'id', None) if student.consultant else None
        })
        
        # 超级管理员和管理员可以访问所有考生
        if user.is_superuser or getattr(user, 'role', None) in ['SA', 'IA']:
            logger.debug("超级用户或管理员，权限检查通过")
            return True
        
        # 咨询师只能访问自己负责的考生
        if getattr(user, 'role', None) == 'CS':
            has_access = student.consultant == user
            logger.debug("咨询师角色权限检查结果", extra={
                'consultant_id': user.id,
                'expected_consultant': getattr(student.consultant, 'id', None),
                'access_granted': has_access
            })
            return has_access
        
        logger.debug("未知角色，拒绝访问")
        return False