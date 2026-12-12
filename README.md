<div align="center">

# LzyGaokaoHelper-v2

**面向高考志愿填报咨询机构的数字化工作平台 · 后端服务**

RAG招生知识库 + LLM智能分析 + Agent辅助填报，支撑从考生建档、需求量化、志愿方案生成到报告交付的完整高招咨询业务流

[![Python](https://img.shields.io/badge/Python-3.12-3776AB.svg)](https://www.python.org/) [![Django](https://img.shields.io/badge/Django-6.0-092E20.svg)](https://www.djangoproject.com/) [![DRF](https://img.shields.io/badge/Django%20REST%20Framework-3.16-A30000.svg)](https://www.django-rest-framework.org/) [![LangGraph](https://img.shields.io/badge/LangGraph-1.2-1C3C3C.svg)](https://github.com/langchain-ai/langgraph) [![Milvus](https://img.shields.io/badge/Vector%20DB-Milvus%20Lite-00A277.svg)](https://milvus.io/) [![MySQL](https://img.shields.io/badge/MySQL-8.0-4479A1.svg)](https://www.mysql.com/)

</div>

## 简介

**LzyGaokaoHelper-v2** 是一套面向高考志愿填报咨询机构的数字化工作平台。

项目的定位是「半自动」：AI 负责检索、测算与给出候选，咨询师负责判断与确认。

它把三类能力接入咨询师的日常工作： **招生数据知识库**（院校名单、专业目录、招生计划与历年录取数据的统一检索）、**大模型分析**（需求量化、报告生成）与**志愿方案编排**（自然语言指令驱动）。

## 功能特性

### 业务流程

- **考情参数**：参数先由系统计算，再经人工审定，可按需重算
- **产品管理**：咨询机构管理员按年维护服务产品
- **考生档案**：考生信息、结构化档案（分数、批次、专业与地域偏好、约束条件、咨询备注）
- **订单支付**：服务产品、订单、收款记录；已付清订单自动派生服务进度
- **服务进度**：按阶段推进的时间线，考生工作台据此展示当前待办
- **志愿方案**：方案保存、版本快照与回滚、参考数据依据漂移检测与显式重算
- **方案导出**：支持PDF / Word / Excel 三种格式

### AI 分析

- **需求量化**：通过LLM把考生提供、咨询师录入的自然语言需求解析为结构化偏好，并自动回写档案，支持识别偏好之间的语义冲突
- **一分一段换算**：基于一分一段表数据完成分数与位次的等效换算
- **录取梯度测算**：按等效分分差将候选划分为冲刺 / 稳妥 / 保底三档
- **志愿方案生成**：在梯度约束下以匈牙利算法完成志愿排布
- **AIGC报告**：方案解读、优化建议、确认话术三类报告，支持SSE流式生成
- **Prompt版本管理**：提示词模板集中注册，通过环境变量切换版本，无需改动业务代码
- **用量观测**：每次模型调用记录用量日志，并提供统计命令

### RAG 知识库

- **语料构建**：以招生数据为源自动合成检索语料，输出带元数据契约的JSONL
- **三路召回融合**：向量（Milvus）+ 关键词（BM25）+ 结构化条件（SQL）三路召回，以RRF融合排序
- **结构化硬约束**：省份、考试类型、年份等条件作为后置过滤，保证结果集合精确

### Agent 编排

- **LangGraph 状态图**：意图识别 → 规划 → 工具执行 → 结果组装 → 人工确认门，结果不足时自动重规划
- **工具集**：院校检索、专业检索、地域筛选、梯度计算、批量填充、报告导出、外部知识库问答
- **HITL人工确认**：状态机管理方案生命周期，确认与退回均写入审计轨迹

### 系统管理

- **四类角色**：高考咨询师、数据分析师、机构管理员、超级管理员
- **权限初始化与校验**：一键初始化用户组权限，并提供一致性校验命令
- **Django Admin后台**：各业务模型数据维护（支持招生数据Excel / CSV批量导入）

## 界面预览

数据管理后台（Django Admin，`/control/`）承担招生数据的日常维护。

下图为招生专业代码库的列表与筛选、录入专业组时的招生代码选择、一分一段表及其记录维护（数据为测试数据）。

| 招生专业代码库 | 录入专业组（选择招生代码）|
| --- | --- |
| <img src="docs/screenshots/admin-admission-major-code.png" alt="招生专业代码库列表与筛选" width="420"> | <img src="docs/screenshots/admin-group-code-picker.png" alt="录入专业组时选择招生代码" width="420"> |

| 一分一段表 | 一分一段表（记录维护） |
| --- | --- |
| <img src="docs/screenshots/admin-score-rank-list.png" alt="一分一段表列表" width="420"> | <img src="docs/screenshots/admin-score-rank-form.png" alt="一分一段表记录维护" width="420"> |

## 系统架构

```mermaid
flowchart TD
    FE["Vue 3前端<br/>(lzygaokaohelper-v2-admin)"]
    NG["Nginx<br/>静态资源直出 + 后端反代"]
    DJ["Gunicorn<br/>Django运行承载"]
    DB[("MySQL<br/>招生与业务数据")]
    RD[("Redis<br/>缓存 · 会话 · 方案锁")]
    MV[("Milvus Lite<br/>BM25本地索引")]
    LLM["阿里云百炼API<br/>Qwen3.8 LLM / Embedding"]

    FE -->|HTTPS| NG
    NG --> DJ
    DJ --> DB
    DJ --> RD
    DJ --> MV
    DJ --> LLM
```

## 技术栈

| 类别 | 选型 |
| --- | --- |
| 语言与框架 | Python 3.12、Django 6.0 |
| 数据库与缓存 | MySQL 8.0、Redis|
| 向量与检索 | Milvus Lite（嵌入式）、HNSW 索引、Cosine 相似度、rank_bm25 + jieba |
| 大模型 | 阿里云百炼API：Qwen3.8系列模型（qwen3.8-flash 默认，qwen3.8-max 旗舰档，qwen3.7-text-embedding 向量模型），可根据业务需求更换其他支持模型 |
| Agent 编排 | LangGraph 1.2 |
| 部署 | Docker、Gunicorn 27、Nginx 1.27 |

## 快速开始

### 方式一：Docker Compose 部署（生产形态）

Compose 编排四个服务：`web`（Django + Gunicorn，仅容器网络内 8001 端口）、`nginx`（对外 80 / 443）、`mysql`、`redis`。

1. 获取代码并准备配置

```bash
git clone https://github.com/Lzy20021010/lzygaokaohelper-v2.git
# 国内网络可改用 Gitee 镜像：https://gitee.com/lzy20021010/lzygaokaohelper-v2.git
cd lzygaokaohelper-v2
cp .env.example .env
```

打开 `.env`，填写[环境变量](#环境变量)中标注为必填的项。数据库口令与模型密钥请自行设置并妥善保管。

2. 准备挂载目录（均为 git 忽略的运行时资源）

```bash
mkdir -p deploy/nginx/certs deploy/nginx/webroot frontend-dist rag_corpus rag_index logs
```

- `frontend-dist/`：放入前端仓库 `pnpm build:antd` 的构建产物（`apps/web-antd/dist` 整个目录的内容）
- `deploy/nginx/certs/`：放入 TLS 证书与私钥，并同步修改 `deploy/nginx/lzygaokaohelper-v2.conf` 中的 `server_name` 与证书文件名

3. 构建并启动

```bash
docker compose build web
docker compose up -d
docker compose ps
```

> 镜像默认使用阿里云内网软件源。在非阿里云ECS环境构建时请显式指定：
>
> ```bash
> docker compose build --build-arg APT_MIRROR=mirrors.aliyun.com --build-arg PIP_MIRROR=mirrors.aliyun.com web
> ```

4. 初始化数据库与权限

```bash
docker compose exec web python manage.py migrate
docker compose exec web python manage.py init_permissions
docker compose exec web python manage.py verify_permissions
docker compose exec web python manage.py createsuperuser
```

5. 访问

- 业务前端：`https://<你的域名>/`
- 管理后台：`https://<你的域名>/control/`

> **部署须知**
>
> - Gunicorn 固定为单 worker 多线程（默认 8 线程，`GUNICORN_THREADS` 可调）：Milvus Lite 的本地库文件与检索服务单例均要求单进程独占，请勿调高 `workers`
> - Nginx 配置为模板（`deploy/nginx/templates/default.conf.template`），域名与证书文件名由 `.env` 的 `NGINX_SERVER_NAME` / `NGINX_SSL_CERT_FILE` / `NGINX_SSL_KEY_FILE` 注入；模板**仅在容器启动时渲染**，改模板或改这三键后需 `docker compose up -d nginx`（recreate）才生效，`reload` 不够
> - 运行日志持久化到宿主机 `logs/`，随容器重建保留
> - `ALIYUN_BASE_URL` **无默认值，必须在 `.env` 显式配置；生产环境须填写专属端点**

### 方式二：本地开发

1. 安装依赖

```bash
pip install -r requirements.txt
```

> `mysqlclient` 需要本机具备 C 编译工具链与 MySQL 客户端库；Windows 用户请参考 [mysqlclient 官方安装说明](https://pypi.org/project/mysqlclient/)。

2. 准备配置

```bash
cp .env.example .env
```

填写数据库与 Redis 连接信息、`ALIYUN_API_KEY`，并把本地访问域名写入 `DJANGO_ALLOWED_HOSTS`、`DJANGO_CSRF_TRUSTED_ORIGINS`、`DJANGO_CORS_ALLOWED_ORIGINS`（三项均无代码默认值，留空会导致请求被拒绝）。

3. 初始化

```bash
python manage.py migrate
python manage.py init_permissions
python manage.py createsuperuser
```

4. 启动

```bash
python manage.py runserver
```

管理后台位于 `http://<DJANGO_ALLOWED_HOSTS 中配置的地址>:8000/control/`（须与第2步填写的域名/IP一致，否则会被Django拦截）。

## 环境变量

下表配置项均可经 `.env` 注入，模板见 `.env.example`（以该文件的分组与注释为准）。模板未列出的可选项（`MILVUS_URI`、`PROMPT_VERSION`、`GUNICORN_THREADS`、`WPS_KWIKI_CLI`）需要调整时可直接追加到 `.env`。

| 变量 | 必填 | 默认值 | 说明 |
| --- | --- | --- | --- |
| `DJANGO_SECRET_KEY` | 是 | 无 | Django 密钥，生产环境必须自行设置 |
| `DJANGO_DEBUG` | 否 | `true` | 生产环境请设为 `false` |
| `DJANGO_ALLOWED_HOSTS` | 是 | 无 | 允许的 Host，逗号分隔 |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | 是 | 无 | 受信任的源（含协议），逗号分隔 |
| `DJANGO_CORS_ALLOWED_ORIGINS` | 是 | 无 | 跨域放行的源，逗号分隔 |
| `DJANGO_STATIC_ROOT` | 否 | `staticfiles/` | collectstatic 输出目录 |
| `DJANGO_LOG_DIR` | 否 | `logs/` | 运行日志目录 |
| `DB_NAME` | 否 | `lzygaokaohelper-v2` | 数据库名 |
| `DB_USER` | 否 | 见 `settings.py` | 数据库用户，建议自行指定 |
| `DB_HOST` / `DB_PORT` | 否 | `localhost` / `3306` | Compose 下自动指为 `mysql` |
| `DB_PASSWORD` | 是 | 无 | 数据库密码 |
| `DB_ROOT_PASSWORD` | Compose 必填 | 无 | MySQL 容器初始化的 root 密码 |
| `REDIS_HOST` / `REDIS_PORT` / `REDIS_DB` | 否 | `127.0.0.1` / `6379` / `0` | Compose 下自动指为 `redis` |
| `REDIS_PASSWORD` | 是 | 无 | Redis 连接口令（Compose 下同时作为服务端 requirepass） |
| `ALIYUN_API_KEY` | 是 | 无 | 阿里云百炼 API Key |
| `ALIYUN_BASE_URL` | 是 | 无 | 模型服务接入点，生产环境须为专属端点 |
| `DJANGO_SUPERUSER_USERNAME` / `_PASSWORD` / `_EMAIL` | 否 | 无 | `createsuperuser --noinput` 时读取（交互式创建则无需配置） |
| `MILVUS_URI` | 否 | `rag_index/milvus_admission.db` | 向量库地址；保持默认即嵌入式模式 |
| `PROMPT_VERSION` | 否 | `v3` | Prompt 模板版本 |
| `GUNICORN_THREADS` | 否 | `8` | Gunicorn 线程数 |
| `WPS_KWIKI_CLI` | 否 | 自动查找 | 外部知识库问答工具所依赖的 `kwiki-cli` 路径（进程环境变量，未列入 `.env.example`），未安装时该工具不可用 |
| `NGINX_SERVER_NAME` | 是 | 无 | 站点域名（`server_name`），模板渲染 |
| `NGINX_SSL_CERT_FILE` | 是 | 无 | SSL 证书文件名（只填文件名，如 `example.com.pem`） |
| `NGINX_SSL_KEY_FILE` | 是 | 无 | SSL 私钥文件名（只填文件名，如 `example.com.key`） |
| `ALIYUN_DEFAULT_MODEL` | 否 | `qwen3.8-flash` | 默认 LLM 模型 |
| `ALIYUN_MODEL_FLASH` | 否 | `qwen3.8-flash` | flash 档 LLM 模型 |
| `ALIYUN_MODEL_MAX` | 否 | `qwen3.8-max` | max 档 LLM 模型 |
| `ALIYUN_EMBEDDING_MODEL` | 否 | `qwen3.7-text-embedding` | 向量模型 |
| `ALIYUN_AGENT_DEFAULT_MODEL` | 否 | 复用 `ALIYUN_DEFAULT_MODEL` | Agent 默认模型 |
| `ALIYUN_AGENT_FC_MODEL` | 否 | 复用 `ALIYUN_DEFAULT_MODEL` | Agent Function Calling 模型 |
| `BATCH_UG_ENABLED` | 否 | `false` | 本科批开关 |
| `AI_ANALYSIS_ENABLED` | 否 | `true` | 是否启用 AI 分析 |
| `AI_ANALYSIS_PRIMARY_STRATEGY` | 否 | `qwen` | 主要分析策略 |
| `AI_ANALYSIS_FALLBACK_ENABLED` | 否 | `true` | 是否启用降级策略 |
| `AI_ANALYSIS_FALLBACK_ORDER` | 否 | `['qwen', 'rule']` | 降级顺序 |
| `AI_ANALYSIS_PLAN_SLOTS_GK` | 否 | `40` | 普通高考专科批志愿数量上限 |
| `AI_ANALYSIS_PLAN_SLOTS_VE` | 否 | `30` | 高职分类考试志愿数量上限 |
| `AI_ANALYSIS_GRADIENT_METHOD` | 否 | `score_gap` | 定档方法 |
| `AI_ANALYSIS_GRADIENT_LOOKBACK_YEARS` | 否 | `3` | 等效分回看年数 |
| `AI_ANALYSIS_GRADIENT_GAP_AGGREGATE` | 否 | `mean` | 分差聚合方式 |
| `AI_ANALYSIS_GRADIENT_ACTIVE_PROFILE` | 否 | `default` | 默认档位 profile |
| `AI_ANALYSIS_GRADIENT_RUSH_MAX` | 否 | `-5` | 冲刺档上界 |
| `AI_ANALYSIS_GRADIENT_STABLE_MIN` | 否 | `-5` | 稳妥档下界 |
| `AI_ANALYSIS_GRADIENT_STABLE_MAX` | 否 | `5` | 稳妥档上界 |
| `AI_ANALYSIS_GRADIENT_SAFE_MIN` | 否 | `5` | 保底档下界 |
| `AI_ANALYSIS_GRADIENT_BAND_SOFT_RUSH` | 否 | `-20` | 冲刺档软边界 |
| `AI_ANALYSIS_SIMILAR_REF_ENABLED` | 否 | `true` | 相似参考开关 |
| `AI_ANALYSIS_WINDOW_ENABLED` | 否 | `true` | 候选窗口开关 |
| `AI_ANALYSIS_WINDOW_MODE` | 否 | `soft` | 候选窗口模式 |
| `AI_ANALYSIS_WINDOW_BAND_AGGRESSIVE` | 否 | `40` | 激进档窗口半径 |
| `AI_ANALYSIS_WINDOW_BAND_BALANCED` | 否 | `30` | 均衡档窗口半径 |
| `AI_ANALYSIS_WINDOW_BAND_CONSERVATIVE` | 否 | `25` | 保守档窗口半径 |
| `AI_ANALYSIS_WINDOW_DEFAULT_RISK` | 否 | `balanced` | 默认风险档 |
| `AI_ANALYSIS_WINDOW_LIMIT_GK` | 否 | `3400` | 普通高考候选池上限 |
| `AI_ANALYSIS_WINDOW_LIMIT_VE` | 否 | `1300` | 高职分类考试候选池上限 |
| `AI_ANALYSIS_TIER_ENABLED` | 否 | `true` | 档位锚点开关 |
| `AI_ANALYSIS_TIER_P_LO` | 否 | `0.85` | 合格档位分位下界 |
| `AI_ANALYSIS_TIER_D_SAFE` | 否 | `50.0` | 保底 fit 衰减带宽 |
| `AI_ANALYSIS_TIER_SAFE_OVER` | 否 | `50.0` | 保底过深相对告警带宽 |
| `AI_ANALYSIS_TIER_POOL_MIN_N` | 否 | `30` | 档位样本下限 |
| `AI_ANALYSIS_TIER_SLOT_RATIOS` | 否 | 见 `settings.py` | 四层志愿配比 |
| `AI_ANALYSIS_GAP_MODE` | 否 | `eq` | gap 口径 |

## 数据准备与索引构建

仓库不包含招生数据与向量索引，需按下述步骤自行准备。

### 招生基础数据

| 数据 | 导入方式 |
| --- | --- |
| 院校、专业目录、招生代码、招生专业、专业组 | Django Admin Excel / CSV 导入|
| 一分一段表 | Django Admin Excel / CSV 导入（导入列含批次线标记）；或 `python manage.py import_score_rank --file <CSV>`（支持 `--dry-run` 预校验） |
| 批次控制线 | Django Admin 导入的「批次线标记」列/单条记录编辑；或 `python manage.py mark_batch_line`（只在一分一段表既有行上打标记，不新增行） |

### RAG 索引

依次执行四步，产物写入 `rag_corpus/` 与 `rag_index/`：

```bash
# 1. 由招生数据合成语料 JSONL
python manage.py build_rag_corpus
# （可选）按元数据契约校验语料
python manage.py validate_rag_corpus
# 2. 语料向量化（调用 Embedding 接口，产生模型用量）
python manage.py embed_corpus
# 3. 构建 BM25 关键词索引
python manage.py build_bm25_index
# 4. 向量导入 Milvus 集合（按主键幂等）
python manage.py build_vector_index
```

## 用户与权限

| 角色代码 | 角色 | 说明 |
| --- | --- | --- |
| `CS` | 高考咨询师 | 面向考生的日常业务操作 |
| `AS` | 数据分析师 | 招生数据的查看与导入 |
| `IA` | 机构管理员 | 机构级管理（产品管理等） |
| `SA` | 超级管理员 | 全部权限，由 `createsuperuser` 或 `create_users` 创建 |

```bash
python manage.py init_permissions        # 初始化用户组权限
python manage.py verify_permissions     # 校验权限落库与配置一致
python manage.py create_users --interactive   # 交互式创建用户
python manage.py create_users --username <name> --role <CS|AS|IA|SA> --email <email> --first-name <名> --last-name <姓>
```

> 请勿在生产环境使用 `create_users --batch-create`，该选项仅用于生成演示账号。

## HTTP API

所有业务接口以 Token（Bearer）鉴权，通过 `POST /user_role/api/auth/login/` 获取。Nginx 仅反向代理下列前缀。

| 模块 | 前缀 | 主要能力 |
| --- | --- | --- |
| `user_role` | `/user_role/api/` | 登录、登出、个人资料、修改密码、咨询师列表 |
| `core_data` | `/core_data/api/` | 院校、招生专业、专业组、偏好选项、位次推荐等基础数据查询 |
| `workflow` | `/workflow/api/` | 考生、档案、订单与支付、进度、志愿方案（保存 / 快照 / 回滚 / 导出）、考情参数、产品、仪表盘 |
| `ai_analysis` | `/ai_analysis/api/` | 需求量化、录取预测、方案生成、报告生成（含 SSE）、分析记录 |
| `rag` | `/rag/api/` | 混合检索 `search/` |
| `agent` | `/agent/api/` | 自然语言指令驱动 Agent `command/` |
| Django Admin | `/control/` | 后台管理与数据导入导出 |

### 试运行 Agent

编排相关命令均提供零模型调用的确定性路径：

```bash
python manage.py agent_tools --list                       # 查看已注册工具
python manage.py agent_run --input "<自然语言指令>" --dry-run   # 全图试跑至人工确认门
python manage.py run_agent_demo --dry-run                 # 核心场景演示
python manage.py agent_state --matrix                     # 打印状态机转移矩阵
```

## 目录结构

```
lzygaokaohelper-v2/
├── LzyGaokaoHelper/        # 项目配置（settings 环境变量驱动，业务参数见 settings.py）
├── common/                 # 省份常量、缓存管理
├── core_data/              # 招生基础数据：院校、专业目录、招生计划、专业组、一分一段表
├── user_role/              # 认证、用户与角色、权限初始化与校验
├── workflow/               # 考生、档案、订单支付、方案、考情参数、产品
├── ai_analysis/            # 需求量化、梯度测算、方案生成、AIGC 报告、Prompt 注册表、评测
├── rag/                    # 语料构建、Embedding、Milvus / BM25 索引、三路召回与融合
├── agent/                  # LangGraph 状态图、节点、工具、状态机、人工确认
├── static/admin/           # Django Admin界面扩展
├── deploy/                 # Gunicorn与Nginx 配置
├── docs/screenshots/       # README界面截图
├── Dockerfile
├── docker-compose.yml
├── .env.example            # 环境变量模板
└── requirements.txt
```

## 相关仓库

- LzyGaokaoHelper-v2-admin（前端）：[GitHub](https://github.com/Lzy20021010/lzygaokaohelper-v2-admin) ｜ [Gitee](https://gitee.com/lzy20021010/lzygaokaohelper-v2-admin)
