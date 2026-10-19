# -*- coding: utf-8 -*-
"""M4-4 · Prompt 注册表——仓库内版本化的提示词唯一读取口。

设计（M4-4 词 §〇/§五）：
- prompt_id → version → templates/<version>/<file>.txt；git 即版本库，CHANGELOG.md 记语义变更；
- 生效版本 = settings.PROMPT_VERSION（环境变量 PROMPT_VERSION 可注入，缺省 v1），
  **切换版本不改任何 .py 业务代码**；
- 🔴 string.Template.substitute（禁 str.format / 禁 safe_substitute）：大 f-string 里的
  JSON 花括号无需转义即可原样保留；缺键必须当场 KeyError；
- 🔴 未知 prompt_id / 未知版本 → PromptNotFound（继承 KeyError），绝不回退“随便找一个”；
- 模板寻址基于 __file__（不依赖 CWD，manage.py 与 worker 启动目录可能不同）。
"""

from pathlib import Path
from string import Template

from django.conf import settings

TEMPLATES_DIR = Path(__file__).resolve().parent / 'templates'

# prompt_id -> 版本 -> 模板文件名（相对 templates/）
_REGISTRY = {
    "agent.tool_router.system":   {"v1": "agent_tool_router.system.txt"},
    "demand.analysis.system":     {"v1": "demand_analysis.system.txt"},
    "demand.analysis.user":       {"v1": "demand_analysis.user.txt"},
    "report.generation.system":   {"v1": "report_generation.system.txt"},
    "report.generation.user":     {"v1": "report_generation.user.txt"},
    "report.instruction.in":      {"v1": "report_instruction.in.txt"},
    "report.instruction.op":      {"v1": "report_instruction.op.txt"},
    "report.instruction.co":      {"v1": "report_instruction.co.txt"},
}

PROMPT_IDS = tuple(sorted(_REGISTRY))


class PromptNotFound(KeyError):
    """未知 prompt_id / 未知 version / 模板文件缺失（不得静默兜底）。"""


def active_version():
    """当前生效版本：settings.PROMPT_VERSION，缺省 'v1'。"""
    return getattr(settings, 'PROMPT_VERSION', None) or 'v1'


def _template_path(prompt_id, version):
    """寻版：注册表内映射优先；未注册版本沿用**同一文件名**在 templates/<version>/ 下查找
    （§八：整目录复制 vN→vN+1 即可切版，不改任何 .py）；目录/文件不存在 → PromptNotFound，
    绝不回退“随便找一个”。"""
    if prompt_id not in _REGISTRY:
        raise PromptNotFound('未知 prompt_id=%r' % (prompt_id,))
    fname = _REGISTRY[prompt_id].get(version) or _REGISTRY[prompt_id]['v1']
    path = TEMPLATES_DIR / version / fname
    if not path.is_file():
        raise PromptNotFound('prompt %s 无版本 %r（模板缺失：%s）' % (prompt_id, version, path))
    return path


def get_prompt(prompt_id, version=None):
    """原始模板文本（含 $ 占位符），UTF-8 读取，行尾逐字节保留。"""
    return _template_path(prompt_id, version or active_version()).read_text(encoding='utf-8')


def tag(prompt_id, version=None):
    """归因串 "<prompt_id>@<version>"（trace 用）。"""
    return '%s@%s' % (prompt_id, version or active_version())


def render(prompt_id, mapping, version=None):
    """Template.substitute：缺键即 KeyError（禁 safe_substitute，不静默留 $var）。"""
    return Template(get_prompt(prompt_id, version)).substitute(mapping)