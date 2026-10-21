# -*- coding: utf-8 -*-
"""M4-4-OC-1：PROMPT_VERSION 错版号的启动期 fail-fast。

背景：settings.PROMPT_VERSION 可由环境变量注入；若写成不存在的版本（如 v9），
      registry._template_path 会抛 PromptNotFound（KeyError 子类），而该异常
      会被上层 `except Exception` 吞掉 —— workflow/services/PlanExportService.py:70
      会**降级成模板报告并照常返回 200** ⇒ 故障被静默掩盖。

本模块在 Django 启动期（manage.py check / runserver / migrate）注册 system check，
      一旦生效版本不可解析，立即以 Error 级别报出，让错版号在**部署/启动**阶段
      就暴露，而不是等到第一次真实生成才降级。

🔴 只读：本模块只读 templates 目录结构，不写任何文件、不改任何 prompt 内容。
"""

from django.core.checks import Error, register

from .registry import PROMPT_IDS, PromptNotFound, active_version, _template_path


@register()
def check_prompt_version(app_configs=None, **kwargs):
    """校验生效的 PROMPT_VERSION 存在且每个 prompt_id 都能解析到模板文件。

    返回 Error ⇒ `manage.py check` 退出码非 0，部署流水线/启动即失败。
    """
    version = active_version()
    errors = []
    for prompt_id in PROMPT_IDS:
        try:
            _template_path(prompt_id, version)
        except PromptNotFound as exc:
            errors.append(
                Error(
                    "PROMPT_VERSION=%r 无法解析 prompt %r：%s"
                    % (version, prompt_id, exc),
                    hint=(
                        "确认 ai_analysis/prompts/templates/%s/ 目录存在且包含该 "
                        "prompt 的模板文件；或修正环境变量 PROMPT_VERSION。"
                        % version
                    ),
                    id="ai_analysis.E001",
                )
            )
    return errors
