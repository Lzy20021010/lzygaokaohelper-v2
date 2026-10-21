from rest_framework import status
from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework.exceptions import PermissionDenied
from core_data.models import AdmissionMajorCode
from workflow.models import Student
from .BaseAIAnalysisView import BaseAIAnalysisView
from ..services.GradientPredictor import GradientPredictor
from ..permissions import AIAnalysisAccessPermission, IsConsultantOrAdmin
import logging

logger = logging.getLogger(__name__)

class BatchPredictionView(BaseAIAnalysisView, APIView):
    """
    批量录取档位预测API

    功能：
    1. 对同一学生的多个专业进行批量预测
    2. 自动分类冲、稳、保梯度
    3. 按代表分差 Δ 降序排序

    权限要求：同上
    """
    permission_classes = [AIAnalysisAccessPermission, IsConsultantOrAdmin]

    def post(self, request):
        """
        批量预测录取档位

        请求参数：
        {
            "student_id": 1,                          # 学生 ID（必需）
            "admission_major_ids": [123, 124, 125],   # 招生专业 ID 列表（必需）
            "use_student_score": true,                # 是否使用学生成绩（可选）
            "score": 500,                             # 自定义分数（可选）
            "rank": 10000,                            # 自定义位次（可选）
            "admission_year": 2026                    # 招生年份（可选）
        }

        返回结果：
        {
            "success": true,
            "message": "批量预测完成",
            "data": {
                "total": 3,                           # 总预测数
                "rush_count": 1,                      # 冲刺院校数
                "stable_count": 1,                    # 稳妥院校数
                "safe_count": 1,                      # 保底院校数
                "predictions": [                      # 预测结果列表（按代表分差 Δ 降序）
                    {
                        "admission_major_id": 123,
                        "gradient": "safe",
                        "gradient_label": "保底",
                        "confidence": 0.9234,
                        "score_gap": -3.5
                    },
                    ...
                ]
            }
        }
        """
        logger.info("收到批量录取档位预测请求", extra={
            'user_id': request.user.id if request.user.is_authenticated else None,
            'username': getattr(request.user, 'username', None),
            'role': getattr(request.user, 'role', None),
            'client_ip': self._get_client_ip(request),
            'request_size': len(request.data)
        })

        try:
            # 参数验证
            student_id = request.data.get('student_id')
            admission_major_ids = request.data.get('admission_major_ids')
            
            logger.debug("开始验证批量预测请求参数", extra={
                'student_id': student_id,
                'admission_major_count': len(admission_major_ids) if isinstance(admission_major_ids, list) else 0,
                'use_student_score': request.data.get('use_student_score'),
                'admission_year': request.data.get('admission_year')
            })

            if not student_id:
                logger.warning("缺少必要参数：student_id", extra={'received_data_keys': list(request.data.keys())})
                return Response({
                    'success': False,
                    'message': '缺少必要参数：需要 student_id'
                }, status=status.HTTP_400_BAD_REQUEST)
            
            if admission_major_ids is None:
                logger.warning("缺少必要参数：admission_major_ids", extra={'student_id': student_id})
                return Response({
                    'success': False,
                    'message': '缺少必要参数：需要 admission_major_ids'
                }, status=status.HTTP_400_BAD_REQUEST)

            if not isinstance(admission_major_ids, list) or len(admission_major_ids) == 0:
                logger.warning("admission_major_ids 格式无效", extra={
                    'type': type(admission_major_ids).__name__,
                    'length': len(admission_major_ids) if hasattr(admission_major_ids, '__len__') else None
                })
                return Response({
                    'success': False,
                    'message': 'admission_major_ids 必须是非空列表'
                }, status=status.HTTP_400_BAD_REQUEST)

            # 限制批量数量（防止过载）
            if len(admission_major_ids) > 50:
                logger.warning("批量预测数量超限", extra={
                    'student_id': student_id,
                    'requested_count': len(admission_major_ids),
                    'limit': 50
                })
                return Response({
                    'success': False,
                    'message': '单次最多支持 50 个专业的批量预测'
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
            if admission_year:
                logger.debug("使用用户指定的招生年份", extra={
                    'admission_year': admission_year,
                    'source': 'request_param'
                })
            else:
                logger.debug("将使用各专业的默认招生年份")

            # 初始化预测器（可能抛出 FileNotFoundError）
            predictor = GradientPredictor()
            logger.info("初始化批量预测器", extra={
                'predictor_instance': id(predictor),
                'student_id': student_id,
                'major_count': len(admission_major_ids)
            })

            # 批量预测
            predictions = []

            for major_id in admission_major_ids:
                try:
                    admission_major = AdmissionMajorCode.objects.get(pk=major_id)
                    
                    logger.debug("开始预测单个专业", extra={
                        'admission_major_id': major_id,
                        'university_name': getattr(admission_major.admission_code.university, 'name', None),  # 修复v1既有路径缺陷(M1-3留痕)
                        'major_name': getattr(admission_major.major, 'major_name', None)  # 修复v1既有字段名误用(M1-3留痕)
                    })

                    if not admission_year:
                        year = admission_major.admission_code.admission_year
                    else:
                        year = int(admission_year)

                    result = predictor.predict(
                        score=score,
                        rank=rank,
                        admission_major=admission_major,
                        year=year
                    )

                    predictions.append({
                        'admission_major_id': major_id,
                        'gradient': result['gradient'],
                        'score_gap': (result.get('score_gap') or {}).get('gap_rep'),
                        'gradient_label': result['gradient_label'],
                        'confidence': result['confidence'],
                        'scenario': result.get('scenario', 2)
                    })

                    logger.info("单个专业预测成功", extra={
                        'admission_major_id': major_id,
                        'gradient': result['gradient']
                    })

                except AdmissionMajorCode.DoesNotExist:
                    logger.warning("招生专业不存在", extra={'admission_major_id': major_id})
                    predictions.append({
                        'admission_major_id': major_id,
                        'error': '招生专业不存在'
                    })
                except Exception as e:
                    logger.exception(f"预测专业{major_id}失败", extra={
                        'admission_major_id': major_id,
                        'error_type': type(e).__name__,
                        'error_message': str(e)
                    })
                    predictions.append({
                        'admission_major_id': major_id,
                        'error': str(e)
                    })

            # 按代表分差 Δ 降序排序（未定档 score_gap=None 排尾；Δ 可负，显式判 None 不用 `or 0.0`）
            valid_predictions = [p for p in predictions if 'error' not in p]
            valid_predictions.sort(
                key=lambda x: (x.get('score_gap') is not None,
                               x.get('score_gap') if x.get('score_gap') is not None else 0.0),
                reverse=True,
            )
            logger.debug("完成预测结果排序", extra={
                'valid_count': len(valid_predictions),
                'invalid_count': len(predictions) - len(valid_predictions)
            })

            # 统计梯度分布
            rush_count = sum(1 for p in valid_predictions if p['gradient'] == 'rush')
            stable_count = sum(1 for p in valid_predictions if p['gradient'] == 'stable')
            safe_count = sum(1 for p in valid_predictions if p['gradient'] == 'safe')
            logger.info("批量预测完成", extra={
                'student_id': student_id,
                'total_requested': len(admission_major_ids),
                'total_processed': len(valid_predictions),
                'rush_count': rush_count,
                'stable_count': stable_count,
                'safe_count': safe_count
            })

            return Response({
                'success': True,
                'message': f'批量预测完成，共{len(valid_predictions)}个专业',
                'data': {
                    'total': len(valid_predictions),
                    'rush_count': rush_count,
                    'stable_count': stable_count,
                    'safe_count': safe_count,
                    'predictions': valid_predictions
                }
            }, status=status.HTTP_200_OK)

        except FileNotFoundError as e:
            logger.error("模型文件不存在", exc_info=True, extra={
                'error': str(e),
                'student_id': student_id,
                'admission_major_ids': admission_major_ids
            })
            return Response({
                'success': False,
                'message': '模型服务未就绪'
            }, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        except PermissionDenied as e:
            logger.warning("权限不足", extra={
                'user_id': request.user.id,
                'student_id': student_id,
                'error': str(e)
            })
            return Response({
                'success': False,
                'message': '权限不足'
            }, status=status.HTTP_403_FORBIDDEN)

        except Exception as e:
            logger.exception("批量预测过程发生未预期异常", extra={
                'student_id': student_id,
                'admission_major_ids': admission_major_ids,
                'error_type': type(e).__name__,
                'error_message': str(e)
            })
            return Response({
                'success': False,
                'message': f'预测失败：{str(e)}'
            }, status=status.HTTP_500_INTERNAL_SERVER_ERROR)