# -*- coding: utf-8 -*-
"""M4-4 · prompts 包：仅再导出注册表 API，不写逻辑（词 §三）。"""

from .registry import (PROMPT_IDS, PromptNotFound, active_version, get_prompt,
                       render, tag)

__all__ = ['PROMPT_IDS', 'PromptNotFound', 'active_version', 'get_prompt',
           'render', 'tag']