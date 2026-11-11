# CHANGELOG · Prompt 注册表（ai_analysis/prompts）

> 语义变更记录。**v1 = 纯搬迁**：M4-4 将 5 个定义点 + 3 个报告变体从散点源码收口进注册表，
> 渲染产物与改造前**逐字节一致**（9 键 sha256 对照见 `03_开发实施/02_Agent编排层/M4-4_Prompt注册表_改造记录_20261019_v1.md`）。
> 措辞/规则的任何变更属于 M4-2/M4-3 评测集就绪之后的迭代，须新开版本（v2+）并在此登记。

## v1（2026-10-19，M4-4 初版；基线 commit 链 ea7bae6 → 本批）

| prompt_id | 模板文件 | 占位符 | 来源（搬迁前位置） | 语义 |
| --- | --- | --- | --- | --- |
| agent.tool_router.system | agent_tool_router.system.txt | $sid | agent/function_calling.py `_system_prompt` | FC 工具调度器 system 规则 ①~⑤ |
| demand.analysis.system | demand_analysis.system.txt | — | QwenAnalyzer 内联 system 字面量 | 需求分析 system 角色 |
| demand.analysis.user | demand_analysis.user.txt | $text $major_categories $provinces $cities $version_desc $exam_category_examples $year_note | QwenAnalyzer `_build_prompt` 大 f-string | 需求分析主模板（JSON 骨架 + 代码说明） |
| report.generation.system | report_generation.system.txt | — | ReportGenerator 内联 system 字面量 | 报告生成 system 角色 |
| report.generation.user | report_generation.user.txt | $plan_type_label $report_type_name $student_name $exam_type_display $score $rank $candidate_type_display $raw_demand_text $prefs_major $prefs_region $prefs_sch_type $prefs_career_goal $risk_preference $total_volunteers $rush_count $rush_percentage $stable_count $stable_percentage $safe_count $safe_percentage $top_volunteers $instruction | ReportGenerator `_build_prompt` 大 f-string | 报告主模板 |
| report.instruction.in | report_instruction.in.txt | — | report_instructions['IN'] | IN 方案解读指令（800-1000 字） |
| report.instruction.op | report_instruction.op.txt | — | report_instructions['OP'] | OP 优化建议指令（600-800 字） |
| report.instruction.co | report_instruction.co.txt | — | report_instructions['CO'] | CO 确认话术指令（500-600 字） |

（占位符数量核验：`$` 出现次数=上表个数；模板内无游离 `$`。）

## 版本登记规则

- 复制 `templates/vN/` → `templates/vN+1/` 目录整体即可（**无需改 `_REGISTRY`**：未登记的版本
  只要 `templates/<ver>/` 下存在同名模板文件即可生效，见 `registry._template_path`）；
  `_REGISTRY` 的版本映射仅用于「同一 prompt_id 在不同版本用不同文件名」的少数情形。
- 生效切换：环境变量 `PROMPT_VERSION`（或 settings 同名键），不改业务代码；
- 每个版本必须能跑 `manage.py prompt_snapshot --verify`（产物一致性只用于「纯搬迁」类变更；
  语义变更后的新基线，以新版本的快照另立对照，不覆写旧版基线）。

## 格式约定（勿破坏产物）

- `report_instruction.{in,op,co}.txt` 的**行首 12 空格缩进是产物的一部分**（原 Python `'''` 块的
  遗留，M4-4 逐字节搬迁的既定事实）。`M4-4` 的验收判据是 9 键 sha256 **逐字节**比对，
  改措辞时**禁止顺手格式化/去缩进**；若必须改缩进，须同批重录 `prompt_snapshot` 基线。

## v2（2026-10-27，M4-B5）

- `report_generation.user.txt`：末尾追加【输出格式（必须严格遵守）】段，要求模型在正文之后
  另起一行输出 `【亮点】` 标记行，并给 3–5 条**独立判断句**式的亮点，禁止整句照抄正文。
- 动机：D5 —— 旧解析器（`ReportGenerator._parse_response` L456-463）用关键词从正文切句
  充作亮点，而正文同时就是 `content`，结构上必然重复。
- 其余 7 个模板与 v1 **逐字节相同**；回滚只需把 `settings.PROMPT_VERSION` 改回 `'v1'`。

## v3（2026-11-11）

- `demand.analysis.user`：删 `score_req` / `exam_category` / `risk_tol` / `sch_type` / `constraint_req`；改为输出 `dim_pref`（`school_nature` / `school_level` / `school_category` / `candidate_categories` / `tuition_max` / `career_goal` / `special_req` / `other`）。
- 新增考生报考批次入参（`$batch_label` / `$batch_note`）与《职业教育专业目录（2021年版）》三级闭集清单（19 大类 / 97 小类 / 802 专业），禁模型自造专业名。
- `major_preference` 只出 `name`；`cat` / `sub` / `lvl` 由后端按目录归位（`CA`/`SC`/`EX`，`KY` 取消）。
