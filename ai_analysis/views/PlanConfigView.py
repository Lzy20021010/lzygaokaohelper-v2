# -*- coding: utf-8 -*-
"""
志愿填报配置（只读）

GET /api/plan-config/ -> { success: True, data: { volunteer_slots: {GK: 40, VE: 30} } }

🔴 调整方法：改 settings.AI_ANALYSIS_CONFIG['plan']['volunteer_slots'] 后重启后端即生效，
   前端「已填 N/上限」从本端点读取，不需改前端代码。
🔴 本端点只读、无 DB 访问、不调 LLM。
"""
import logging

from django.conf import settings
from rest_framework.response import Response
from rest_framework.views import APIView

from ..permissions import AIAnalysisAccessPermission

logger = logging.getLogger(__name__)

# 兜底默认值：与 PlanGenerator.VOLUNTEER_SLOTS 保持一致
DEFAULT_SLOTS = {'GK': 40, 'VE': 30}


class PlanConfigView(APIView):
    """志愿填报数量配置（按考试类型），只读"""

    permission_classes = [AIAnalysisAccessPermission]

    def get(self, request):
        cfg = (getattr(settings, 'AI_ANALYSIS_CONFIG', {}) or {}).get('plan') or {}
        raw = cfg.get('volunteer_slots') or {}
        slots = dict(DEFAULT_SLOTS)
        for key, val in raw.items():
            if isinstance(val, (int, float)) and int(val) > 0:
                slots[str(key)] = int(val)
        logger.debug("返回志愿上限配置", extra={'volunteer_slots': slots})
        return Response({'success': True, 'data': {'volunteer_slots': slots}})
