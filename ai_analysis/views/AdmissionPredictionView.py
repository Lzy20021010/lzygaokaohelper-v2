from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied
from core_data.models import AdmissionMajorCode
from workflow.models import Student
from .BaseAIAnalysisView import BaseAIAnalysisView
from ..services.ProbabilityPredictor import AdmissionProbabilityPredictor
from ..permissions import AIAnalysisAccessPermission, IsConsultantOrAdmin
import logging

logger = logging.getLogger(__name__)

class AdmissionPredictionView(BaseAIAnalysisView, APIView):
    """
    录取概率预测API
    
    功能：
    1. 单个专业录取概率预测
    2. 批量专业预测（冲稳保梯度分析）
    3. 预测历史记录查询
    
    权限要求：
    - SA/IA: 所有权限
    - CS: 仅可访问负责的学生
    - AS: 无权限
    """
    permission_classes = [AIAnalysisAccessPermission, IsConsultantOrAdmin]
    
    def post(self, request):
        """
        预测录取概率
        
        请求参数：
        {
            "student_id": 1,                          # 学生 ID（必需）
            "admission_major_id": 123,                # 招生专业 ID（必需）
            "use_student_score": true,                # 是否使用学生成绩（可选，默认 true）
            "score": 500,                             # 自定义分数（可选）
            "rank": 10000,                            # 自定义位次（可选）
            "admission_year": 2026                    # 招生年份（可选，默认当前年）
        }
        
        返回结果：
        {
            "success": true,
            "message": "录取概率预测完成",
            "data": {
                "probability": 0.8532,                # 录取概率
                "gradient": "stable",                 # 梯度标签
                "gradient_label": "稳妥",             # 中文说明
                "confidence": 0.9234,                 # 置信度
                "scenario": 1,                        # 场景（1=当年数据可用，2=参考往年）
                "model_version": 178                  # 模型版本（树的数量）
            }
        }
        """
        logger.info("收到录取概率预测请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'method': request.method,
            'path': request.path,
            'client_ip': self._get_client_ip(request)
        })

        try:
            # 参数验证
            student_id = request.data.get('student_id')
            admission_major_id = request.data.get('admission_major_id')
            
            logger.debug("开始验证请求参数", extra={
                'student_id': student_id,
                'admission_major_id': admission_major_id,
                'use_student_score': request.data.get('use_student_score'),
                'admission_year': request.data.get('admission_year')
            })

            if not student_id or not admission_major_id:
                logger.warning("缺少必要参数", extra={
                    'student_id': student_id,
                    'admission_major_id': admission_major_id,
                    'request_data_keys': list(request.data.keys())
                })
                return Response({
                    'success': False,
                    'message': '缺少必要参数：需要 student_id 和 admission_major_id'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # 获取学生并检查权限
            try:
                student = Student.objects.get(pk=student_id)
                
                logger.debug("学生对象获取成功", extra={
                    'student_id': student.id,
                    'student_name': student.name,
                    'exam_type': student.exam_type,
                    'candidate_type': student.candidate_type
                })
                
                # 手动执行对象权限检查并在失败时抛出异常
                self.check_object_permissions(request, student)
                logger.info("权限检查通过", extra={'student_id': student.id, 'user_id': request.user.id})
                
            except Student.DoesNotExist:
                logger.warning("学生不存在", extra={'student_id': student_id})
                return Response({
                    'success': False,
                    'message': '学生不存在'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # 获取招生专业
            try:
                admission_major = AdmissionMajorCode.objects.get(pk=admission_major_id)
                
                logger.debug("招生专业获取成功", extra={
                    'admission_major_id': admission_major.id,
                    'university_name': getattr(admission_major.admission_code.university, 'name', None),  # 修复v1既有路径缺陷(M1-3留痕)
                    'major_name': getattr(admission_major.major, 'major_name', None),  # 修复v1既有字段名误用(M1-3留痕)
                    'admission_year': admission_major.admission_code.admission_year
                })
            except AdmissionMajorCode.DoesNotExist:
                logger.warning("招生专业不存在", extra={'admission_major_id': admission_major_id})
                return Response({
                    'success': False,
                    'message': '招生专业不存在'
                }, status=status.HTTP_404_NOT_FOUND)
            
            # 确定使用的成绩和位次
            use_student_score = request.data.get('use_student_score', True)
            if use_student_score:
                score = student.score
                rank = student.rank
                logger.debug("使用学生档案中的成绩和位次", extra={
                    'score': score,
                    'rank': rank,
                    'source': 'student_profile'
                })
            else:
                score = request.data.get('score')
                rank = request.data.get('rank')
                logger.debug("使用用户提供的自定义成绩和位次", extra={
                    'score': score,
                    'rank': rank,
                    'source': 'request_data'
                })
            
            if not score or not rank:
                logger.warning("缺少成绩或位次信息", extra={
                    'score': score,
                    'rank': rank,
                    'use_student_score': use_student_score
                })
                return Response({
                    'success': False,
                    'message': '缺少成绩或位次信息'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            # 获取招生年份
            admission_year = request.data.get('admission_year')
            if not admission_year:
                admission_year = admission_major.admission_code.admission_year
                logger.debug("使用招生专业的默认年份", extra={
                    'admission_year': admission_year,
                    'source': 'admission_major'
                })
            else:
                logger.debug("使用用户指定的招生年份", extra={
                    'admission_year': admission_year,
                    'source': 'request_param'
                })
            
            # 执行预测
            predictor = AdmissionProbabilityPredictor()
            logger.info("开始执行录取概率预测", extra={
                'student_id': student_id,
                'admission_major_id': admission_major_id,
                'score': score,
                'rank': rank,
                'admission_year': int(admission_year),
                'predictor_instance': id(predictor)
            })
            
            result = predictor.predict(
                score=score,
                rank=rank,
                admission_major=admission_major,
                year=int(admission_year)
            )
            
            logger.info("预测成功", extra={
                'student_id': student_id,
                'admission_major_id': admission_major_id,
                'probability': result['probability'],
                'gradient': result['gradient'],
                'confidence': result['confidence'],
                'model_version': result.get('model_version'),
                'scenario': result.get('scenario')
            })
            
            return Response({
                'success': True,
                'message': '录取概率预测完成',
                'data': result
            }, status=status.HTTP_200_OK)
            
        except FileNotFoundError as e:
            logger.error("模型文件不存在", exc_info=True, extra={
                'error': str(e),
                'student_id': student_id,
                'admission_major_id': admission_major_id
            })
            return Response({
                'success': False,
                'message': '模型服务未就绪，请联系管理员'
            }, status=status.HTTP_503_SERVICE_UNAVAILABLE)
            
        except PermissionDenied as e:
            logger.warning("权限不足", extra={
                'user_id': request.user.id,
                'student_id': student_id,
                'error': str(e)
            })
            return Response({
                'success': False,
                'message': '权限不足：您无权访问该学生的信息'
            }, status=status.HTTP_403_FORBIDDEN)
            
        except Exception as e:
            logger.exception("预测过程发生未预期异常", extra={
                'student_id': student_id,
                'admission_major_id': admission_major_id,
                'error_type': type(e).__name__,
                'error_message': str(e)
            })
            return Response({
                'success': False,
                'message': f'预测失败：{str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)