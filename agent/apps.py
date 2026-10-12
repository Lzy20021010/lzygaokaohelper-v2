# -*- coding: utf-8 -*-
from django.apps import AppConfig


class AgentConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "agent"
    verbose_name = "Agent 编排层"

    # 🔴 M3-1 无 models、无 migrations（M3 不新增业务表）
