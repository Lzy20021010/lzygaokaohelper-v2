from rest_framework.views import APIView
from rest_framework.response import Response

class TestWorkflowAPI(APIView):
    def get(self, request):
        return Response({
            'message': '工作流API模块已成功加载',
            'version': '1.0.0',
            'endpoints': [
                'GET /api/students/ - 考生列表',
                'POST /api/students/ - 创建考生',
                'GET /api/students/{id}/ - 考生详情',
                'PUT/PATCH /api/students/{id}/ - 更新考生',
                'DELETE /api/students/{id}/ - 删除考生',
                'GET /api/students/{id}/profile/ - 获取档案',
                'POST /api/students/{id}/profile/ - 创建/更新档案',
                'GET /api/students/{id}/orders/ - 订单列表',
                'POST /api/students/{id}/orders/ - 添加订单',
                'PUT /api/orders/{id}/ - 更新订单',
                'GET /api/students/{id}/progress/ - 获取进度',
                'PATCH /api/students/{id}/progress/ - 更新进度',
                'GET /api/students/{id}/plans/ - 方案列表',
                'POST /api/students/{id}/plans/ - 创建方案',
                'PUT /api/plans/{id}/ - 更新方案',
                'DELETE /api/plans/{id}/ - 删除方案',
                'POST /api/plans/{id}/export/ - 导出方案',
                'POST /api/students/actions/batch-print/ - 批量打印',
                'POST /api/plans/actions/batch-export/ - 批量导出'
            ]
        })
