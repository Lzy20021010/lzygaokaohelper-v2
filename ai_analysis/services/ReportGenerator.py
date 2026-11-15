from common.utils.CacheManager import CacheManager
from datetime import datetime
from dashscope import MultiModalConversation
from requests.exceptions import ConnectionError as RequestsConnectionError, Timeout as RequestsTimeout
from .dashscope_setup import setup_dashscope
from .llm_usage import extract_usage, record   # M4-5：用量观测唯一收口（旁路，绝不影响业务）
from ..prompts import render   # M4-4：prompt 注册表唯一读取口
setup_dashscope()  # M2-4：统一设置专属域名 base_http_api_url
from django.conf import settings
from django.utils import timezone
from typing import Dict
from workflow.models import Plan
from ..models import AnalysisRequest
from .QwenAnalyzer import QwenDemandAnalyzer
import hashlib
import time
import logging
import re

logger = logging.getLogger(__name__)

class AIGCReportGenerator:
    """
    AIGC个性化报告生成器

    基于千问大模型生成志愿方案解读报告

    支持三种报告类型：
    1. interpretation - 方案解读（AI/CS/SD 方案通用）
    2. optimization - 优化建议（针对 CS 方案）
    3. confirmation - 确认话术（针对 SD 方案）

    使用示例：
        generator = AIGCReportGenerator()
        report_data = generator.generate_report(plan, 'interpretation')
    """

    def __init__(self):
        self.qwen_analyzer = QwenDemandAnalyzer()
        
        logger.info("AIGCReportGenerator 初始化完成", extra={
            'has_qwen_analyzer': bool(self.qwen_analyzer)
        })

    def generate_report(self, plan: Plan, report_type: str = 'IN') -> dict:
        """
        生成志愿方案报告

        Args:
            plan: Plan 对象（可以是 AI/CS/SD 任意类型）
            report_type: 报告类型（两个字母简写）
                - 'IN': 方案解读（interpretation，默认）
                - 'OP': 优化建议（optimization，针对 CS 方案）
                - 'CO': 确认话术（confirmation，针对 SD 方案）

        Returns:
            dict: {
                'title': str,           # 报告标题
                'content': str,         # 报告正文
                'highlights': list,     # 关键亮点（3-5 条）
                'suggestions': list,    # 建议事项（可选）
                'plan_id': int,         # 方案 ID
                'plan_name': str,       # 方案名称
                'plan_type': str,       # 方案类型
                'generated_at': str,    # 生成时间 ISO 格式
            }
        """
        logger.info("开始生成志愿方案报告", extra={
            'plan_id': plan.id,
            'plan_name': plan.name,
            'plan_type': plan.type,
            'report_type': report_type,
            'student_id': plan.student.id
        })

        # 检查缓存
        cache_key = self._generate_cache_key(plan.id, report_type)
        logger.debug("检查报告缓存", extra={'cache_key': cache_key})

        cached_result = CacheManager.get(cache_key)
        if cached_result:
            logger.info("报告缓存命中", extra={'cache_key': cache_key})
            return cached_result

        # 检查是否已存在分析报告（避免重复生成）
        existing_request = AnalysisRequest.objects.filter(
            student=plan.student,
            request_type='RP',
            input_data__plan_id=plan.id,
            input_data__report_type=report_type,
            status='CL'
        ).order_by('-completed_at').first()

        if existing_request and existing_request.result_data:
            logger.info("发现已有完成的分析请求", extra={
                'request_id': existing_request.id,
                'completed_at': existing_request.completed_at.isoformat()
            })

            # 直接返回缓存的结果
            report_data = existing_request.result_data.copy()

            # 添加到 Redis 缓存
            timeout = settings.AI_ANALYSIS_CONFIG.get('cache', {}).get('expire_seconds', 720)
            CacheManager.set(cache_key, report_data, timeout=timeout)
            logger.debug("已有结果已写入缓存", extra={'cache_key': cache_key, 'timeout': timeout})

            return report_data

        # 获取必要的数据
        plan_content = plan.content if isinstance(plan.content, dict) else {}
        student = plan.student
        logger.debug("获取方案内容和学生信息", extra={
            'plan_content_keys': list(plan_content.keys()) if plan_content else [],
            'student_id': student.id
        })

        # 获取学生档案（需求分析结果）
        try:
            student_profile = student.profile
            preferences = student_profile.preferences if student_profile else {}
            raw_demand = student_profile.raw_demand if student_profile else ''
            logger.debug("成功获取学生档案", extra={
                'has_preferences': bool(preferences),
                'raw_demand_length': len(raw_demand) if raw_demand else 0
            })
        except Exception as e:
            logger.warning("获取学生档案失败", exc_info=True, extra={
                'student_id': student.id
            })
            preferences = {}
            raw_demand = ''

        # 构建提示词
        prompt = self._build_prompt(
            plan=plan,
            plan_content=plan_content,
            student=student,
            preferences=preferences,
            raw_demand=raw_demand,
            report_type=report_type
        )
        logger.debug("Prompt 构建完成", extra={'prompt_length': len(prompt)})

        # 调用千问 API 生成报告
        response_text = self._call_qwen_api(prompt)
        logger.info("Qwen API 返回成功", extra={'response_length': len(response_text)})

        report_data = self._parse_response(response_text, plan, report_type)
        logger.info("API 响应解析完成", extra={'highlights_count': len(report_data['highlights'])})

        # 保存到 AnalysisRequest
        self._save_to_analysis_request(
            student=student,
            plan=plan,
            report_type=report_type,
            plan_content_snapshot=plan_content,
            result_data=report_data
        )
        logger.info("分析请求记录已创建", extra={
            'plan_id': plan.id,
            'report_type': report_type
        })

        # 缓存结果
        timeout = settings.AI_ANALYSIS_CONFIG.get('cache', {}).get('expire_seconds', 720)
        CacheManager.set(cache_key, report_data, timeout=timeout)
        logger.debug("报告结果已写入缓存", extra={'cache_key': cache_key, 'timeout': timeout})

        logger.info("志愿方案报告生成完成", extra={
            'plan_id': plan.id,
            'report_type': report_type,
            'result_size': len(report_data['content'])
        })
        return report_data

    # 构建给千问的提示词
    def _build_prompt(self, plan: Plan, plan_content: dict, student,
                     preferences: dict, raw_demand: str, report_type: str) -> str:
        """
        构建发送给 Qwen 模型的 Prompt
        
        Args:
            plan: Plan 对象
            plan_content: 方案内容字典
            student: Student 对象
            preferences: 量化偏好字典
            raw_demand: 原始需求文本
            report_type: 报告类型（IN/OP/CO）
            
        Returns:
            构建完成的 Prompt 字符串
        """
        logger.debug("开始构建报告生成 Prompt", extra={
            'plan_id': plan.id,
            'report_type': report_type,
            'student_id': student.id
        })

        # 根据方案类型调整语气和重点
        plan_type_map = {
            'CS': '高考咨询师专业定制',
            'SD': '考生最终确认'
        }
        plan_type_label = plan_type_map.get(plan.type, '志愿方案')

        # 根据报告类型调整指令（使用两个字母简写）；非 IN/OP/CO 仍回退 IN（M4-4 搬迁，行为等价）
        rtype = report_type if report_type in ('IN', 'OP', 'CO') else 'IN'
        instruction = render("report.instruction.%s" % rtype.lower(), {})

        # 提取关键数据
        optimal_plan = plan_content.get('optimal_plan', [])
        gradient_distribution = plan_content.get('gradient_distribution', {})

        # BE-W16-1：v3 契约——学校类型/职业目标改从 dim_pref 取，拼成中文短语
        dim = preferences.get('dim_pref') or {}
        NATURE_CN = {'PU': '公办', 'PR': '民办', 'SF': '中外合作', 'HM': '港澳合作', 'OB': '境外分校'}
        LEVEL_CN = {'UG': '本科', 'JC': '专科'}
        CAREER_CN = {'EM': '就业', 'PG': '考研', 'CS': '考公', 'EN': '创业', 'SA': '留学', 'UB': '专升本'}
        _natures = [NATURE_CN.get(x, x) for x in (dim.get('school_nature') or [])]
        # BE-W17-5：school_level 改数组；读兼容旧字符串（历史档案 / 旧分析记录）
        _sl_raw = dim.get('school_level')
        _sl_codes = _sl_raw if isinstance(_sl_raw, (list, tuple)) else ([_sl_raw] if _sl_raw else [])
        _levels = [LEVEL_CN.get(x, x) for x in _sl_codes]
        prefs_sch_type = '、'.join([x for x in _natures + _levels if x]) or '无明确要求'
        # BE-W17-4：career_goal 改数组；读兼容旧字符串（历史档案 / 旧分析记录）
        _cg_raw = dim.get('career_goal')
        _cg_codes = _cg_raw if isinstance(_cg_raw, (list, tuple)) else ([_cg_raw] if _cg_raw else [])
        prefs_career_goal = '、'.join([CAREER_CN.get(x, x) for x in _cg_codes]) or '无明确要求'

        # 构建完整提示词
        prompt = render("report.generation.user", {
            'plan_type_label': plan_type_label,
            'report_type_name': self._get_report_type_name(report_type),
            'student_name': plan_content.get('student_name', student.name),
            'exam_type_display': plan_content.get('exam_type_display', student.get_exam_type_display()),
            'score': plan_content.get('score', student.score),
            'rank': plan_content.get('rank', student.rank) or '未提供',
            'candidate_type_display': plan_content.get('candidate_type_display', student.get_candidate_type_display()),
            'raw_demand_text': raw_demand or '未提供详细需求描述',
            'prefs_major': self._format_preferences(preferences.get('major_preference', [])),
            'prefs_region': self._format_preferences(preferences.get('region_preference', [])),
            'prefs_sch_type': prefs_sch_type,
            'prefs_career_goal': prefs_career_goal,
            'risk_preference': plan_content.get('risk_preference', 'balanced'),
            'total_volunteers': len(optimal_plan),
            'rush_count': gradient_distribution.get('rush', {}).get('count', 0),
            'rush_percentage': gradient_distribution.get('rush', {}).get('percentage', 0),
            'stable_count': gradient_distribution.get('stable', {}).get('count', 0),
            'stable_percentage': gradient_distribution.get('stable', {}).get('percentage', 0),
            'safe_count': gradient_distribution.get('safe', {}).get('count', 0),
            'safe_percentage': gradient_distribution.get('safe', {}).get('percentage', 0),
            # T45c（2026-11-14 Lzy 裁定）：原为 optimal_plan[:10] 只喂前 10 条，导致报告正文
            # 只覆盖前 10 个志愿、无法做全局点评。改为全量喂给模型（方法名保留，避免扩散改名）。
            'top_volunteers': self._format_top_volunteers(optimal_plan),
            'instruction': instruction,
        })

        logger.info("Prompt 构建完成", extra={
            'prompt_length': len(prompt),
            'plan_id': plan.id,
            'report_type': report_type
        })
        return prompt

    # 获取报告类型的中文名称
    def _get_report_type_name(self, report_type: str) -> str:
        """
        获取报告类型的中文名称
        
        Args:
            report_type: 报告类型代码（IN/OP/CO）
            
        Returns:
            中文名称
        """
        names = {
            'IN': '方案解读',
            'OP': '优化建议',
            'CO': '确认话术'
        }
        name = names.get(report_type, '报告')
        logger.debug("获取报告类型名称", extra={'report_type': report_type, 'name': name})
        return name

    # 格式化偏好列表
    def _format_preferences(self, prefs) -> str:
        """
        将偏好列表格式化为易读字符串
        
        Args:
            prefs: 偏好数据（字典列表或其他）
            
        Returns:
            格式化后的字符串
        """
        if not prefs:
            logger.debug("偏好列表为空")
            return '未明确'
        if isinstance(prefs, list) and len(prefs) > 0:
            items = []
            for p in prefs[:5]:  # 最多显示 5 个
                if isinstance(p, dict):
                    name = p.get('name', '')
                    items.append(name)
                else:
                    items.append(str(p))
            result = '、'.join(items) + ('...' if len(prefs) > 5 else '')
            logger.debug("偏好列表格式化完成", extra={'result': result})
            return result
        result = str(prefs)
        logger.debug("非列表偏好格式化", extra={'result': result})
        return result

    # 格式化前 N 个志愿
    def _format_top_volunteers(self, volunteers: list) -> str:
        """
        格式化前 N 个志愿用于 Prompt
        
        Args:
            volunteers: 志愿列表
            
        Returns:
            格式化后的多行字符串
        """
        logger.debug("开始格式化志愿列表", extra={'volunteer_count': len(volunteers)})
        
        lines = []
        for i, v in enumerate(volunteers, 1):
            university_name = v.get('university_name', '未知')
            major_name = v.get('major_name', '未知')
            gradient = v.get('gradient_label', '')

            line = f"{i}. {university_name} - {major_name}"
            if gradient:
                parts = []
                if gradient:
                    parts.append(gradient)
                line += f" ({', '.join(parts)})"
            lines.append(line)

        result = '\n'.join(lines)
        logger.debug("志愿列表格式化完成", extra={'line_count': len(lines)})
        return result

    # 调用千问 API 生成报告文本
    def _call_qwen_api(self, prompt: str) -> str:
        """
        调用通义千问 API 生成报告文本
        
        Args:
            prompt: 构建好的提示词
            
        Returns:
            模型返回的原始文本
        """
        logger.info("准备调用 Qwen API 生成报告", extra={
            'prompt_length': len(prompt),
            'model': settings.ALIYUN_BAILIAN_CONFIG.get('DEFAULT_MODEL', 'qwen3.8-flash')
        })

        model_name = settings.ALIYUN_BAILIAN_CONFIG.get('DEFAULT_MODEL', 'qwen3.8-flash')
        api_key = settings.ALIYUN_BAILIAN_CONFIG.get('API_KEY')

        if not api_key:
            logger.error("Qwen API 密钥未配置")
            raise RuntimeError("AI 报告生成功能不可用：缺少 API 密钥")

        # M4-5 有界重试（本批唯一行为变更）：默认 REPORT_MAX_RETRIES=1 ⇒ 最多 2 次尝试；
        # 仅瞬时错误重试（超时/连接异常、429/500/502/503/504），4xx 不重试；最终失败
        # 异常类型与文案与 HEAD 逐字一致。
        max_retries = int(settings.ALIYUN_BAILIAN_CONFIG.get("REPORT_MAX_RETRIES", 1))
        transient_status = (429, 500, 502, 503, 504)

        for attempt in range(max_retries + 1):
            start_time = datetime.now()
            recorded = False   # M4-5：本次 attempt 是否已落 ok=False 留痕（防双记）
            try:
                response = MultiModalConversation.call(
                    model=model_name,
                    messages=[
                        {
                            'role': 'system',
                            'content': [{'text': render('report.generation.system', {})}]
                        },
                        {
                            'role': 'user',
                            'content': [{'text': prompt}]
                        }
                    ],
                    api_key=api_key,
                    temperature=settings.ALIYUN_BAILIAN_CONFIG.get('TEMPERATURE', 0.3),
                    max_tokens=settings.ALIYUN_BAILIAN_CONFIG.get('MAX_TOKENS', 2000),
                    timeout=settings.ALIYUN_BAILIAN_CONFIG.get('TIMEOUT', 60),
                    stream=False
                )

                duration = (datetime.now() - start_time).total_seconds()

                if response.status_code == 200:
                    result_text = response.output.choices[0].message.content[0]['text']
                    logger.info("Qwen API 调用成功", extra={
                        'status_code': response.status_code,
                        'response_length': len(result_text),
                        'duration': duration
                    })
                    record(source="ai_analysis.ReportGenerator", model=model_name,
                           usage=extract_usage(response),
                           latency_ms=int(duration * 1000), attempt=attempt + 1)
                    return result_text
                else:
                    error_msg = f"API 调用失败 (状态码 {response.status_code}): {response.message}"
                    record(source="ai_analysis.ReportGenerator", model=model_name,
                           usage=extract_usage(response),
                           latency_ms=int(duration * 1000),
                           ok=False, attempt=attempt + 1, error=error_msg[:300])
                    recorded = True
                    if response.status_code in transient_status and attempt < max_retries:
                        logger.warning("Qwen API 瞬时状态码 %s，重试第 %d/%d 次",
                                       response.status_code, attempt + 2, max_retries + 1)
                        time.sleep(1)
                        continue
                    # HEAD 原样保留（含 extra['message'] 撞 LogRecord 保留字 KeyError 的
                    #  既有遮蔽行为——本批修序只为让瞬时状态重试可达，不修该日志怪癖）。
                    logger.warning("Qwen API 返回非成功状态", extra={
                        'status_code': response.status_code,
                        'message': response.message,
                        'duration': duration
                    })
                    raise Exception(error_msg)

            except Exception as e:
                duration = (datetime.now() - start_time).total_seconds()
                if (isinstance(e, (RequestsTimeout, RequestsConnectionError))
                        and attempt < max_retries):
                    if not recorded:
                        record(source="ai_analysis.ReportGenerator", model=model_name,
                               latency_ms=int(duration * 1000), ok=False,
                               attempt=attempt + 1,
                               error=("%s: %s" % (type(e).__name__, e))[:300])
                    logger.warning("Qwen API 瞬时异常（%s），重试第 %d/%d 次：%s",
                                   type(e).__name__, attempt + 2, max_retries + 1, e)
                    time.sleep(1)
                    continue
                logger.error("Qwen API 调用异常", exc_info=True, extra={
                    'error_type': type(e).__name__,
                    'error_message': str(e),
                    'duration': duration
                })
                if not recorded:
                    record(source="ai_analysis.ReportGenerator", model=model_name,
                           latency_ms=int(duration * 1000), ok=False,
                           attempt=attempt + 1, error=str(e)[:300])
                raise RuntimeError(f"Qwen API 调用失败：{str(e)}")

    # 🔴 B5：亮点结构化段标记。模型必须原样输出这一行（含中文方括号）。
    HIGHLIGHT_SECTION_MARK = '【亮点】'

    # 亮点条目允许的编号前缀：`1. ` / `1、` / `- ` / `• ` / `* `
    _HIGHLIGHT_PREFIX_RE = re.compile(r'^(?:[0-9]{1,2}\s*[.、．)）]|[-•*·])\s*')

    @staticmethod
    def _normalize_text(text: str) -> str:
        """归一化用于子串比对：去掉所有空白。"""
        return ''.join((text or '').split())

    @classmethod
    def _extract_highlight_section(cls, response_text: str):
        """取【亮点】段原文（全文最后一个标记之后的部分）；无标记返回 None。"""
        idx = (response_text or '').rfind(cls.HIGHLIGHT_SECTION_MARK)
        if idx < 0:
            return None
        return response_text[idx + len(cls.HIGHLIGHT_SECTION_MARK):]

    @classmethod
    def _clean_highlight_items(cls, section_text: str):
        """把【亮点】段切成干净的条目列表（去编号、去空行、去重，保序）。"""
        items = []
        seen = set()
        for raw in (section_text or '').split('\n'):
            line = raw.strip()
            if not line:
                continue
            # 段落内若又出现下一个段标记，视为该段结束
            if line.startswith('【') and line.endswith('】'):
                break
            line = cls._HIGHLIGHT_PREFIX_RE.sub('', line).strip()
            if not line:
                continue
            key = cls._normalize_text(line)
            if not key or key in seen:
                continue
            seen.add(key)
            items.append(line)
        return items

    @classmethod
    def _extract_highlights(cls, response_text: str):
        """提取亮点，返回 (highlights, source)。

        source 取值：
          'section'  —— 来自模型输出的【亮点】段（正常路径）
          'none'     —— 无该段；🔴 返回空列表而**不回退关键词切句**

        🔴 为什么不回退：旧实现用关键词从 response_text 切句，而 response_text
           同时就是 content（L476）⇒ 切出来的句子**必然是 content 的子串**，
           这就是 D5「亮点与正文重复」的根因。宁可亮点为空（前端已有空态），
           也不要制造重复内容。
        """
        body = response_text or ''
        section = cls._extract_highlight_section(body)
        if section is None:
            return [], 'none'

        body_norm = cls._normalize_text(
            body[:body.rfind(cls.HIGHLIGHT_SECTION_MARK)]
        )
        items = []
        for item in cls._clean_highlight_items(section):
            # 二次保险：即便在段内，凡整条是正文子串的一律剔除
            if cls._normalize_text(item) and cls._normalize_text(item) in body_norm:
                continue
            items.append(item)
            if len(items) >= 5:
                break
        return items, 'section'

    # 【亮点】段之后若还有别的段（如【建议】），从该段起原样保留
    _NEXT_SECTION_RE = re.compile(r'\n\s*【[^】]{1,10}】')

    @classmethod
    def _strip_highlight_section(cls, text: str) -> str:
        """从正文中剥掉【亮点】段（该段已由 highlights 单独渲染，留在正文里会被前端再画一遍）。

        - 无该段 ⇒ 原样返回（绝大多数存量报告走这支）
        - 段后仍有其它段（如【建议】）⇒ 只删本段，其后内容原样保留
        - 段在末尾 ⇒ 直接截断并 rstrip，不产生尾随空行
        """
        raw = text or ''
        idx = raw.rfind(cls.HIGHLIGHT_SECTION_MARK)
        if idx < 0:
            return raw
        tail = raw[idx + len(cls.HIGHLIGHT_SECTION_MARK):]
        m = cls._NEXT_SECTION_RE.search(tail)
        rest = tail[m.start():] if m else ''
        return (raw[:idx].rstrip() + rest).strip()

    def _parse_response(self, response_text: str, plan: Plan, report_type: str) -> dict:
        """
        解析千问 API 的响应
        
        Args:
            response_text: 模型返回的原始文本
            plan: 对应的 Plan 对象
            report_type: 报告类型
            
        Returns:
            格式化后的报告数据字典
        """
        logger.debug("开始解析 Qwen API 响应", extra={
            'response_length': len(response_text),
            'plan_id': plan.id,
            'report_type': report_type
        })

        # 🔴 B5：亮点只从模型显式输出的【亮点】段取；无该段则留空，
        # 绝不回退到「从正文按关键词切句」（那正是 D5 重复的根因）。
        highlights, highlight_source = self._extract_highlights(response_text)
        if not highlights:
            logger.warning("报告未解析出亮点（模型未按格式输出【亮点】段）", extra={
                'plan_id': plan.id,
                'report_type': report_type,
                'highlight_source': highlight_source,
            })

        # 尝试提取建议（针对 optimization 类型）
        # 🔴 B5 修复：本分支的句子源独立取自 response_text，
        # 不再依赖 highlights 段已移除的 `sentences` 局部变量（原 NameError 根因）。
        suggestions = []
        if report_type == 'OP':
            for sentence in (response_text or '').split('\n'):
                if any(keyword in sentence for keyword in ['建议', '注意', '风险', '考虑']):
                    suggestions.append(sentence.strip())
                    if len(suggestions) >= 3:
                        break

        # 🔴 D5 真修：正文里剥掉【亮点】段，否则前端「正文 + 亮点列表」会把它画两遍
        content = self._strip_highlight_section(response_text)

        result = {
            'title': f'{plan.name} - {self._get_report_type_name(report_type)}报告',
            'content': content,
            'highlights': highlights,
            'suggestions': suggestions,
            'plan_id': plan.id,
            'plan_name': plan.name,
            'plan_type': plan.type,
            'generated_at': datetime.now().isoformat(),
            'report_type': report_type
        }

        logger.info("API 响应解析完成", extra={
            'result_keys': list(result.keys()),
            'highlights_count': len(highlights),
            'suggestions_count': len(suggestions),
            'highlight_source': highlight_source,          # ← B5 新增
        })
        return result

    def _save_to_analysis_request(self, student, plan, report_type: str,
                                  plan_content_snapshot: Dict, result_data: Dict):
        """
        保存报告结果到 AnalysisRequest 记录
        
        Args:
            student: Student 对象
            plan: Plan 对象
            report_type: 报告类型
            plan_content_snapshot: 方案内容快照
            result_data: 生成的报告数据
        """
        logger.info("开始保存报告到分析请求记录", extra={
            'student_id': student.id,
            'plan_id': plan.id,
            'report_type': report_type
        })

        try:
            AnalysisRequest.objects.create(
                student=student,
                raw_text=f"为志愿方案 {plan.name} 生成{self._get_report_type_name(report_type)}报告",
                request_type='RP',
                input_data={
                    'plan_id': plan.id,
                    'plan_name': plan.name,
                    'report_type': report_type,
                    'plan_content_snapshot': plan_content_snapshot
                },
                result_data=result_data,
                status='CL',
                completed_at=timezone.now()
            )
            logger.info("分析请求记录创建成功")
        except Exception as e:
            logger.error("保存分析请求记录时发生异常", exc_info=True, extra={
                'student_id': student.id,
                'plan_id': plan.id
            })
            raise

    def _generate_cache_key(self, plan_id: int, report_type: str) -> str:
        """
        生成报告缓存键
        
        Args:
            plan_id: 方案 ID
            report_type: 报告类型
            
        Returns:
            缓存键字符串
        """
        key_string = f"plan:{plan_id}:report:{report_type}"
        key_hash = hashlib.md5(key_string.encode('utf-8')).hexdigest()
        rev = CacheManager.get_revision(f'p{plan_id}')
        cache_key = CacheManager.get_key('ai_analysis', 'report',
                                          f'gen:p{plan_id}:r{rev}:{key_hash}')
        
        logger.debug("生成报告缓存键", extra={'cache_key': cache_key})
        return cache_key

