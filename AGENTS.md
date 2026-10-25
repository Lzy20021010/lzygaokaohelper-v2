# AGENTS.md（项目永久记忆）

> 本文件是本仓库 Codex 会话的持久记忆载体，自动随会话加载。维护约定：只增不改历史事实；事实变化时追加更正记录。

## 项目协作事实

- PM 工作文件夹（根路径）＝ F:\计算机综合文档\软件开发与项目管理\S-2026-Lzy高招咨询业务智能平台v2 （2026-10-25 由 Lzy 确认并记录）。
  - 下发的词（提示词）位于相对子路径 03_开发实施/00_IDE执行提示词/<文件名> ；跨盘跨仓，IDE 默认看不到 ⇒ 每笔必须按「五件套」自证后再开跑：① 根路径 ② 相对子路径 ③ 字节数 ④ 行数 ⑤ md5。
  - PM 侧长期记忆/红线/技术事实另存于该根路径下 .workbuddy/memory/（MEMORY.md / REDLINE.md / TECH_FACTS.md / 每日日志）。
- 仓库布局：后端＝本仓库 E:\Django\LzyGaokaoHelper-v2 ；前端＝E:\Django\LzyGaokaoHelper-v2-admin（Vben5 pnpm，主应用 apps/web-antd）。
- 环境：conda gaokao_v2_env，直调 /d/ProgramData/anaconda3/envs/gaokao_v2_env/python.exe；MySQL lzygaokaohelper-v2；Redis DB0；Celery；Milvus。
