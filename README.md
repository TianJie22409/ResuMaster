# ResuMaster — 个人求职与学习数字员工

基于 **OpenAI Agents SDK** 从零搭建的个人智能体与数字员工项目。

## 设计原则：先打磨 Agent 内核，再包产品外壳

项目按 **三阶段、强解耦** 推进：
1. **阶段一（已完成）**：专注在命令行（CLI）下把 `resumaster/` 核心能力做扎实——覆盖任务规划、工具调用、多智能体协作、长期记忆、人机协同与 MCP 外部接入；
2. **阶段二（已完成）**：在 `resumaster/` 完全稳定后，仿照 `rebuilt_assisstant`（原神智能助手 Python 复刻版）的分层架构，在外围套上 FastAPI + SSE + 数据库 + 用户鉴权 + 前端页面，升级为可部署的多用户 Web 产品（Web 壳只调用 `resumaster`，核心配置与业务代码保持解耦）；
3. **阶段三（已完成）**：在不推翻前两阶段的前提下做体验精进——看板详情、回答去符号、`/` 联想、界面内自定义模型、联网工具、过程细节开关、会话管理、多模态传图。

一句话概括：**内核只管智能，外壳只管产品；依赖只从上往下走。**

---

## 快速开始（克隆后 3 步跑起来）

```bash
# 1. 安装依赖（需先安装 uv：https://docs.astral.sh/uv/）
uv sync

# 2. 复制配置模板并填入你自己的大模型 API Key（.env 已被 .gitignore 忽略，不会上传）
cp .env.example .env    # Windows PowerShell 用：Copy-Item .env.example .env

# 3. 启动 Web 版（或运行 `uv run python main.py` 启动命令行版）
uv run uvicorn app.main:app --host 127.0.0.1 --port 8001
```

启动后浏览器打开 `http://127.0.0.1:8001`（Windows 也可直接双击 `start.bat`）。

---

## 项目全景

### 1. 它能替你做什么

| 场景 | 你怎么做 | 背后是谁 |
|---|---|---|
| 问"今天有什么待办 / 帮我记一条" | 直接说人话 | 执行专员 + 待办工具 |
| 给一个求职目标，要一份多步计划 | 说目标即可 | 规划专员 + 计划看板 |
| "考考我 / 模拟面试" | 会自动交接给导师，多轮对练 | 面试辅导导师（handoff） |
| "我简历里写了什么" | 先检索你的知识库再回答，并标引用 | RAG（混合检索 + 重排） |
| 导入简历 / JD / 面经 | 网页上传，或丢进 `data/knowledge/` | 知识库入库 + 向量化 |
| 发飞书消息、写飞书文档 | 说需求，**发出去前必须你点头** | 飞书协同专员 + MCP + 审批 |
| "去网上看看这个页面" | 公开网页直接抓；登录过的网站带登录态抓 | 联网工具 |
| "这张图里是什么" | 聊天框点「传图」 | 多模态（模型需支持视觉） |
| 嫌回答里有 `**`、`\|` 这类符号 | 已自动处理 | 提示词层 + 显示层双重清洗 |

### 2. 团队分工（内核的 5 位数字员工）

```
                 ┌──────────────── ResuMaster总控主管 ────────────────┐
                 │  日常问答 / 派活 / 汇总 / 长期记忆 / 技能    │
                 └───┬───────────────┬──────────────┬─────────┘
        as_tool 派活 │      as_tool 派活│      handoff 交接│
                     ▼               ▼              ▼
              规划专员          执行与资料专员      面试辅导导师
           拆计划/更新进度     待办/笔记/知识库/联网   模拟面试/逐题点评
                                     │
                            （连上飞书 MCP 时多一位）
                                     ▼
                              飞书协同专员（发消息/云文档/多维表格）
```

两种协作模式都用上了：

- **Agent-as-Tool**（`agent.as_tool(...)`）：主管把规划专员、执行专员包装成工具，按需派活并统一汇总，控制权始终在主管手里；
- **Handoff**（`handoff(...)`）：模拟面试这种需要持续多轮对练的场景，主管把话筒直接交给导师，聊完导师再交回主管。

### 3. 架构分层

```
浏览器（static/index.html，单文件前端）
   │  fetch + SSE（Cookie 鉴权、POST body、逐帧解析）
   ▼
app/main.py ── routers/（服务员：收参数、验登录、调 service，不写业务）
                  │
                  ▼
               services/（厨师：写业务，不抛 HTTP 异常，可被脚本直接调用）
                  │
        ┌─────────┴──────────┐
        ▼                    ▼
   app/db/（4 张表）    resumaster/（内核：智能体 + 工具 + 记忆 + 知识库）
```

**依赖只能从上往下走**：

- 内核永远不 import FastAPI / SQLAlchemy / ORM；
- 外壳永远不改内核的业务逻辑（阶段三只在用户批准后给内核加了"可选参数"，不传参数时行为与原来完全一致）。

### 4. 目录地图

```
ResuMaster/
├── main.py                 命令行版入口（uv run python main.py 永远能跑）
├── resumaster/              【内核】Agent 本体
│   ├── agents/             coordinator（主管 + create_team）/ planner / executor / coach / feishu
│   │                       + style.py（说话风格要求，阶段三第 2 关）
│   ├── runner.py           流式运行层：把 SDK 原始事件翻译成统一的 StreamEvent
│   ├── llm.py              模型接入：Chat Completions / Responses 两种协议
│   ├── config.py           配置中心：3 层覆盖（环境变量 > 项目 .env > 共享 .env）
│   ├── commands.py         命令行快捷指令（/team /memory /kb /plan /skills /context …）
│   ├── hitl/               人机协同：风险分级审批策略 + 终端审批卡片
│   ├── memory/             长期记忆（SQLite，WAL + 线程锁）
│   ├── knowledge/          RAG：切块 / 向量 / BM25 / RRF / 重排 / 引用溯源
│   ├── planning/           任务计划（结构化模型 + data/plans.json 看板）
│   ├── skills/             技能按需加载（渐进式披露）
│   ├── context/            上下文压缩（按完整轮次边界滚动摘要）
│   ├── mcp_client/         外部 MCP 配置加载（mcp_servers.json + ${VAR} 注入）
│   └── tools/              工具箱：clock / self_info / notes / todos / web（联网）
├── app/                    【外壳】Web 产品
│   ├── main.py             入口：lifespan 建表 + 连 MCP + 建团队；装路由；挂静态文件
│   ├── config.py           Web 专属配置（端口 8001 / SESSION_SECRET / DB_URL / 审批超时）
│   ├── routers/            auth / chats / approvals / dashboard / knowledge / commands / models / web_sessions
│   ├── services/           users / chats / approvals / panels / team / model_configs / web_sessions
│   ├── schemas/            dto.py（入参校验）/ vo.py（出参白名单）
│   └── db/                 models.py（4 张表）/ database.py（连接 + 旧库补列）
├── static/index.html       单文件前端（三栏：会话 / 聊天 / 看板 + 审批/详情/模型/联网弹窗）
├── skills/                 技能 SOP（resume-star / jd-analysis / mock-interview-rubric）
├── tests/                  conftest.py（环境隔离 + 假模型）/ test_shell.py（39 条用例）
├── data/                   个人数据（不进 Git）
├── web.sqlite              Web 外壳数据库（不进 Git）
├── start.bat / test.bat    一键启动 / 一键跑测试
├── .env.example            配置模板（真密钥在 .env，不进 Git）
└── HANDOFF.md              交接文档（铁律、接口契约、每一关的踩坑记录）
```

### 5. 数据都存在哪

| 位置 | 内容 | 进 Git |
|---|---|---|
| `web.sqlite` | 用户、会话、聊天记录、**自定义模型（含 API Key）** | 否 |
| `data/knowledge.sqlite` | 知识库文档、切块、向量 | 否 |
| `data/memory.sqlite` | 长期记忆 | 否 |
| `data/todos.json` / `data/plans.json` | 待办 / 任务计划 | 否 |
| `data/notes/*.md` | 学习笔记 | 否 |
| `data/knowledge/*` | 导入知识库的原始文档 | 否 |
| `data/web_sessions/*.json` | 联网登录态（只存 Cookie，不存密码） | 否 |
| `.env` | 密钥 | 否 |

想换位置：`DB_URL` 管 `web.sqlite`，`DATA_DIR` 管 `data/` 整个目录。

### 6. 关键设计决策

1. **内核与外壳解耦**：内核一行命令就能跑（`uv run python main.py`），外壳只是把它包成产品；内核不碰 HTTP，外壳不碰智能体逻辑。
2. **无损历史落库**：内核的对话历史是 SDK 的 JSON 列表，形状不统一（普通消息 / 带 `tool_calls` 的助手消息 / `function_call` / `function_call_output`）。所以 `messages` 表除了显示用的 `role` / `content`，还用 `item_json` 存**原始 JSON 全文**，喂回内核时一个字段都不丢。
3. **SSE 只用 `data:` 帧**：事件类型写在 JSON 的 `type` 字段里，前端用 `fetch` + `ReadableStream` 手动按 `\n\n` 切帧（`EventSource` 做不到带 Cookie 和 POST body）。
4. **流式三件套**：生成器里**单独开数据库 session**（请求级的会在流结束前被回收，表现为"刷新后历史没了"）、**落库放 `finally`**（中途报错也不丢消息）、**末尾永远补一帧 `end`**（前端不会一直转圈）。
5. **审批用"号码牌 + Future"**：内核遇到高风险工具会暂停，外壳造一个 `approval_id` 推给网页，然后用 `asyncio.Future` 挂起等用户点按钮，点完**同一条流**继续跑完。
6. **越权统一回 404**：查任何东西都带 `user_id` 过滤，别人的会话对你来说"不存在"（回 403 等于告诉对方它存在）。
7. **密钥永不回传**：自定义模型的 API Key 明文存库（用户要求），但出参里只有掩码 `sk-a****mnop`——结构上就不可能漏给前端。
8. **测试零 token**：用假的 `stream_turn` 替换真模型 + 临时数据库 + 临时数据目录，另有一条守卫断言检查真实 `data/` 一个字节都没变。

---

## 阶段一：Agent 主体框架（先做完这一阶段）

### 已完成
- [x] **第 0 关：地基、分层配置与 Git 存档**
  - 使用 `uv` 管理 Python 3.12 环境与 `openai-agents`、`pydantic-settings` 依赖
  - 实现 3 层配置覆盖（环境变量 > 项目 `.env` > 可选共享 `AGENT_ENV_FILE`）及厂商中立别名兼容
  - 配置 `.gitignore` 保护密钥与本地隐私数据
  - 关键文件：`resumaster/config.py`（`get_settings()` 带 `lru_cache`，整个进程只读一次）、`.env.example`
  - 设计要点：配置名厂商中立（`LLM_*`），同时用 `AliasChoices` 兼容共享文件里已有的 `MINIMAX_*`，换厂商不改业务代码
- [x] **第 1 关：点亮最小大脑（单 Agent + 短期记忆）**
  - 完成 `resumaster/llm.py`（适配 OpenAI 兼容模型，关闭官方云端 tracing）
  - 完成 `Agent` + `Runner.run` 命令行多轮对话循环与内存级短期上下文
  - 设计要点：为什么用 `OpenAIChatCompletionsModel` 而不是直接传模型名字符串——SDK 默认走较新的 Responses API，而大多数第三方/国产模型兼容的是通用的 Chat Completions
- [x] **第 2 关：工具调用（Tool Calling）**
  - 构建 3 组 8 个本地工具：时间感知（`clock.py`）、求职待办（`todos.py`）、本地 Markdown 笔记（`notes.py`）
  - 实现工具路径沙盒安全限制与终端工具调用轨迹可视化（`/tools`）
  - 设计要点：笔记标题会被清洗成安全文件名（`re.sub(r'[\\/:*?"<>|]+', "_", ...)`），保证文件一定落在 `data/notes/` 内，Agent 误操作也碰不到别的目录
- [x] **第 3 关：任务规划（Task Planning）**
  - 基于 Pydantic 构建结构化计划模型（`TaskPlan` / `PlanStep`）与持久化看板（`data/plans.json`）
  - 实现 `create_plan`、`get_current_plan`、`update_plan_step`、`revise_plan`（Plan-and-Execute + 动态重规划）
  - 为 `plans.json` / `todos.json` 加入线程锁（`threading.Lock`），防止模型并行调用工具时产生写覆盖
  - 增加 `/plan` 实时进度看板快捷指令

### 接下来待做（核心能力补齐）
- [x] **第 4 关：多智能体协作（Multi-Agent Collaboration）与实时流式输出**
  - 封装解耦流式运行层 `resumaster/runner.py`（基于 `Runner.run_streamed()`，为后续阶段二 FastAPI SSE 复用打好基础）
  - 拆分为 4 人数字员工团队：**ResuMaster总控主管（Coordinator）** + **规划专员（Planner）** + **执行与资料专员（Executor）** + **面试辅导导师（Coach）**
  - 同时落地 `agent.as_tool(...)`（主管派活并统一汇总）与双向 `handoffs`（模拟面试场景直接交接与回切）
  - 终端实时打印 `[委派专员]`、`[工具调用]`、`[团队交接]` 与逐字打字机式流式回答（新增 `/team`、`/home` 指令）
  - 设计要点：子智能体包成工具时关闭 `strict_json_schema`（`tool.strict_json_schema = False`），兼容 MiniMax 等模型
- [x] **第 5 关：长期记忆（Long-Term Memory）**
  - 基于 Python 内置 `sqlite3`（WAL 模式 + 线程锁）建立 `data/memory.sqlite`，按 `profile / preference / progress / fact` 分类持久化，支持去重更新与重要度排序
  - 实现 3 个记忆工具（`save_memory` / `search_memory` / `delete_memory`），支持跨会话读写与关键词召回
  - 基于 SDK 动态 `instructions` 实现 `with_long_term_memory(...)`，全团队 4 位成员自动共享用户档案，重启不失忆
  - 终端新增 `/memory` 快捷指令，随时零费用查看长期记忆档案
- [x] **第 6 关：人机协同（Human-in-the-Loop, HITL）**
  - 搭建 `resumaster/hitl/policy.py` 分级风险审批体系：静态必拦（`delete_todo`、`delete_memory`）+ 动态条件拦（`save_note` 新建自动放行、覆盖已有笔记时才拦截）
  - 升级 `resumaster/runner.py` 支持 SDK 原生 `needs_approval` + `RunState` 断点恢复，完美打通“总控主管 → 子专员（`as_tool`）→ 顶层审批冒泡”
  - 终端交互支持 `y`（批准）、`a`（本次对话始终放行）、`n`（拒绝）以及**直接输入修改意见纠偏**（通过 `rejection_message` 反馈给模型调整行动）
  - 为第 7 关 MCP 自动投递简历、发送邮件提前立好安全防线
  - 设计要点：审批不是"拦下来问你"，而是把运行状态导出成 `RunState`，拿到你的决定后再喂回 Runner 从断点继续——所以拒绝也不会丢掉已经做的工作
- [x] **第 7 关：MCP 外部能力接入（以飞书官方 MCP 为例，热插拔架构）**
  - 建立配置驱动的 `mcp_servers.json` + 极薄加载层 `resumaster/mcp_client/loader.py`，复用 SDK 原生 `MCPServerStdio`、`MCPServerStreamableHttp` 与 `MCPServerManager` 生命周期管理
  - 默认预置飞书官方 `@larksuiteoapi/lark-mcp`（支持消息 `preset.im.default`、云文档 `preset.doc.default`、多维表格 `preset.base.default`），密钥通过 `${FEISHU_APP_ID}` / `${FEISHU_APP_SECRET}` 从 `.env` 注入，绝不落入 JSON
  - 新增第 5 位成员「飞书协同专员」（`resumaster/agents/feishu.py`），并将所有外部 MCP 写/发/删/改权限类操作自动接入第 6 关人机协同审批（只读放行、外发必拦）
  - 终端新增 `/mcp` 状态面板，实时展示连接协议、自动发现的工具及 `[需审批]` 标记（后续同样方式可热插拔招聘抓取、发邮件等更多 MCP）
  - 设计要点：`drop_failed_servers=True`——某个 MCP 连不上就跳过它，绝不拖垮整个服务
- [x] **第 8 关：RAG 知识库检索（Retrieval-Augmented Generation）**
  - 支持导入个人简历、面经、岗位 JD、技术文档（Markdown / TXT / PDF / DOCX / CSV / TSV / XLSX）并进行文档切块与向量化入库
  - 实现「混合检索（关键词 + 语义向量）+ 重排（Rerank）+ 引用溯源」的检索工具（Agentic RAG）
  - 接入面试辅导导师与执行专员，实现基于个人专属资料库的精准问答与面试出题
  - 详细用法见本文末尾「第 8 关 RAG 知识库使用说明」
- [x] **第 10 关：上下文压缩（Context Compaction）**
  - 监控短期对话 `history` 估算 Token 与轮次，超过阈值时自动按「完整轮次边界」将早期对话压缩成结构化滚动摘要，保留最近原始对话，绝不拆断工具调用对（`function_call` / `function_call_output`）
  - 支持多轮滚动再压缩与模型故障时的规则兜底摘要，解耦封装为 `StreamEvent("context_compacted")`（阶段二 Web SSE 可直接复用）
  - 终端新增 `/context`（零费用查看上下文占用）与 `/compact`（手动立即压缩）指令
  - 设计要点：摘要以「user 摘要 + assistant 确认」锚点对放在开头，满足所有大模型严格的 user/assistant 交替角色要求
- [x] **第 11 关：技能模块按需加载（Skills / Progressive Disclosure）**
  - 按业界标准 `skills/<name>/SKILL.md` 沉淀 3 套求职核心 SOP：`resume-star`（简历 STAR 改写）、`jd-analysis`（岗位 JD 深度拆解）、`mock-interview-rubric`（5 维度面试官评分表）
  - 实现两层渐进式披露：可组合中间件 `with_skills_directory(...)` 平时仅向提示词注入极简目录省 Token；命中任务时由智能体调用 `load_skill` 按需加载完整规范
  - 热插拔零代码扩展：随时新增 `skills/<自定义技能>/SKILL.md` 自动生效，终端新增 `/skills` 与 `/skills <技能名>` 快捷指令
  - 详细用法见本文末尾「第 11 关 Skills 技能模块扩展说明」

### 可选扩展（日后想起了再做）
- [ ] **第 9 关（暂缓）：输入/输出护栏（Guardrails）**
  - 利用 SDK 原生 `input_guardrails` 与 `output_guardrails` 建立双向安全防线
  - 输入端拦截提示词注入（Prompt Injection，防御外部招聘网页或恶意文本劫持指令）
  - 输出端做隐私与敏感信息脱敏检查（防止 API Key、手机号、身份证号等意外泄露）

---

## 阶段二：产品化工程外壳（学 `rebuilt_assisstant` 的样式，分 7 关做）

> **参考样板**：`rebuilt_assisstant`（原神智能助手 Python 复刻版）。
> 它的外壳把「鉴权、会话、持久化、流式、前端、测试」六件事装进 5 层，并规定**依赖只能从上往下走**：
> `main → routers → services → (db / 内核)`。
> 我们照这个样式做，区别只有两点：**内核换成 `resumaster/`（5 人团队 + MCP + 审批 + RAG + 技能），并且阶段二期间内核一行不改**。

### 一、目标目录（学它的分层）

```
ResuMaster/
├── main.py                 命令行版入口（保持不动，uv run python main.py 永远能跑）
├── resumaster/              Agent 内核（阶段二期间保持不动）
├── app/                    【新增】Web 外壳
│   ├── main.py             入口：装路由、建表、挂静态文件、lifespan 管 MCP
│   ├── config.py           Web 专属配置（端口 / SESSION_SECRET / DB_URL / 审批超时）
│   ├── routers/            前台：auth.py / chats.py / approvals.py / dashboard.py / knowledge.py
│   ├── services/           厨师：users.py / chats.py / approvals.py / panels.py
│   ├── schemas/            小票：dto.py（入参）/ vo.py（出参）
│   └── db/                 仓库：models.py（三张表）/ database.py（连接）
├── static/index.html       单文件前端（登录 + 会话列表 + 流式气泡 + 审批弹窗 + 看板侧栏）
├── tests/test_shell.py     假模型跑全链路（零 token、临时数据库）
└── start.bat               一键启动（系统禁止 .ps1，用 .bat）
```

> 阶段三又新增了 4 个路由（`commands.py` / `models.py` / `web_sessions.py`）和 4 个服务（`model_configs.py` / `web_sessions.py` 等），`models.py` 也从 3 张表变成 4 张表，详见「阶段三」。

### 二、照抄它的 8 条规矩

1. **分层 + 单向依赖**：routers 只收参数、取当前用户、调 service；service 写业务；内核不碰数据库和 HTTP。
2. **DTO / VO 分离**：入参只管校验，出参只管对外，密码哈希永远漏不到前端。
3. **service 不抛 HTTP 异常**：业务冲突抛 `ValueError`，由 router 翻译成 409 / 401，service 才能被脚本直接调用。
4. **鉴权只做三件事**：密码存 `PBKDF2 + 随机盐` 哈希；登录发**签名 Cookie**（`uid + 过期时间` 用 HMAC 签名，服务端不查表）；每次请求验签名。Cookie 设 `HttpOnly + SameSite=Lax`。
5. **越权防护**：查会话必须带 `user_id` 过滤，改个 ID 也读不到别人的会话。
6. **流式里单独开数据库连接**，落库放 `finally`（否则"刷新后历史没了"），最后补一帧 `end`。
7. **SSE 只用 `data:` 帧**，事件类型写在 JSON 的 `type` 字段里，前端按 `type` 分支（前端用 `fetch` + `ReadableStream` 手动切帧）。
8. **测试用假模型替换真模型** + 临时数据库，零 token、不碰真实数据。

### 三、必须比它多做的 5 件事（它没有、但我们不能缺）

1. **人工审批**：内核第 6 关的审批刹车必须接到网页上（号码牌 `approval_id` + `asyncio.Future` 挂起等待，同意 / 始终放行 / 拒绝并附修改意见）。
2. **防重入锁**：同一会话上一轮没跑完，第二条消息返回 `409`（它的历史会被并发写乱）。
3. **多智能体事件**：把内核 9 种 `StreamEvent` 映射成 SSE（团队交接、委派专员、工具轨迹、上下文压缩都要能看到）。
4. **看板 + 知识库上传**：零 token 只读面板（团队 / 计划 / 待办 / 笔记 / 记忆 / 知识库 / 技能 / MCP）+ 网页上传文档入库。
5. **端口用 8001**：本机 8000 被系统占用（netstat 查不到监听者，但拒绝绑定）。

### 四、七关路线（每关：讲设计 → 写代码带中文注释 → 真机测试 → Git 存档 → 等确认）

- [x] **第 1 关：骨架、配置与健康检查**
  - 新增 `app/main.py`、`app/config.py`、`static/index.html`（先放个标题）、`start.bat`
  - 配置加载顺序：环境变量 > 项目 `.env` > 可选共享 `AGENT_ENV_FILE`；端口默认 `8001`
  - 接口：`GET /health`（ok / model / api_key_configured / db）
  - 验收：打开 `http://127.0.0.1:8001` 看到页面，`/health` 返回 ok，`/docs` 可用
  - 要点：`/health` 只说"配了没有"，绝不把 API Key 本身返回出去
- [x] **第 2 关：数据库三张表 + 注册登录**
  - 新增 `app/db/models.py`（`users` / `conversations` / `messages`）、`app/db/database.py`、`schemas/dto.py`、`schemas/vo.py`、`services/users.py`、`routers/auth.py`
  - 接口：`POST /api/auth/register|login|logout`、`GET /api/me`
  - 前端：登录 / 注册框
  - 验收：注册即登录；登出后 `/api/me` 返回 401；数据库里密码是哈希不是明文
  - 要点：哈希格式是 `pbkdf2_sha256$轮数$盐$哈希`，120000 轮
- [x] **第 3 关：会话管理与历史落库**
  - 新增 `services/chats.py`、`routers/chats.py`（会话部分）
  - 接口：`GET/POST /api/conversations`、`GET /api/conversations/{id}/messages`
  - 前端：左侧会话列表 + 新建 + 点开看历史
  - 验收：刷新页面历史还在；换账号看不到别人的会话
  - 要点：`messages` 必须能**无损还原**内核历史（`history` 是 SDK 的 JSON 列表，`tool_calls` / `tool_call_id` 都要留），所以用 `item_json` 存原文；`conversations.last_agent` 记住"上一轮谁在接待"，下一轮按名字把 Agent 实例找回来，交接才能跨轮生效
- [x] **第 4 关：SSE 流式对话（接内核 + MCP）**
  - `app/main.py` 的 `lifespan`：连 MCP + `create_team()`；`services/chats.py` 调 `resumaster.runner.stream_turn`
  - 事件映射：`text` / `tool_start` / `tool_result` / `agent_switch` / `handoff` / `compacted` / `done` / `error` / `end`
  - 前端：流式气泡 + 工具轨迹卡片
  - 验收：字一个个蹦出来；刷新后历史还在；关闭服务后没有 MCP 僵尸进程
  - 要点：响应头要带 `Cache-Control: no-cache` 和 `X-Accel-Buffering: no`，否则中间层一缓冲流式就变一次性返回
- [x] **第 5 关：人工审批 + 防重入锁**
  - 新增 `services/approvals.py`（等候室 + Future）、`routers/approvals.py`
  - 接口：`POST /api/approvals/{approval_id}`、`GET /api/approvals/pending`
  - 前端：审批弹窗（同意 / 始终放行 / 拒绝并写意见）
  - 验收：AI 要删待办 → 弹窗 → 拒绝 → **同一条流里继续跑完**；5 分钟无响应或网页关掉自动拒绝；重复提交被拒；并发第二条消息 409
  - 要点：`approval_required` 里的 `interruption` 是 SDK 对象、不能进 JSON，只挑 `tool_name` / `agent_name` / `arguments` 发给前端
- [x] **第 6 关：看板面板 + 知识库上传**
  - 新增 `services/panels.py`、`routers/dashboard.py`、`routers/knowledge.py`
  - 接口：`GET /api/dashboard/{team,plan,todos,notes,memories,knowledge,skills,mcp}`、`POST /api/knowledge/upload`
  - 前端：侧边看板 + 上传按钮
  - 验收：看板数据与命令行 `/team` `/plan` `/memory` `/kb` 一致；上传 `.md` 后知识库多一篇；`.exe` 被拦下
  - 要点：零 token 的关键是 `list_todos.__wrapped__()`——`@function_tool` 把函数包成了"帽子"，取出帽子下面的原函数直接调，才不用经过大模型
- [x] **第 7 关：全链路测试与交付**
  - 新增 `tests/test_shell.py`（假模型 + 临时数据库）、更新 `start.bat` 与本 README
  - 验收：注册 → 建会话 → SSE 全事件 → 审批 → 落库 → 登出失效，全部通过且零 token、不碰真实数据

### 五、刻意不照搬它的地方

1. **Web 配置不进内核**：`SESSION_SECRET`、端口、CORS 只放 `app/config.py`，`resumaster/config.py` 一个字都不加。
2. **工具层不反向依赖 Web**：内核工具永远不 import FastAPI / ORM。
3. **建表放 `lifespan`**（它是在 `import` 时建表，测试得抢着改环境变量）；我们本来就要 `lifespan` 管 MCP，顺手一起做。
4. **多用户数据隔离留到后面**：待办 / 笔记 / 计划 / 长期记忆 / 知识库现在仍是单用户 `data/` 目录；将来用 `ContextVar` 按 `user_id` 切到 `data/users/{user_id}/`。
5. **审批与防重入必须有**：它没有这两样，我们不能省。

### 六、外壳搭建规范（以后往里加功能，照这套来）

这一节把上面散落的规矩收成一张"施工图"，加新接口时逐条对照。

1. **新接口放哪**：`routers/<模块>.py` 写路由 → `services/<模块>.py` 写业务 → 需要落库就改 `db/models.py`；`main.py` 里 `app.include_router(...)` 一行装上。
2. **路由函数只做三件事**：收参数（用 DTO 校验）、取当前用户（`Depends(current_user)`）、调 service 并把异常翻译成 HTTP 状态码。
3. **入参用 DTO，出参用 VO**：DTO 只管格式（长度、必填、`Literal` 枚举）；VO 决定前端能看到什么（不该给的字段压根不写，比如密码哈希、API Key）。
4. **service 不抛 HTTPException**：业务错误抛 `ValueError` / 返回 `None`，由 router 翻译（`None` → 404，`ValueError` → 400/409）。
5. **越权一律 404**：任何"按 id 取东西"的查询都必须同时带 `user_id` 条件；查不到就是 404，不回 403。
6. **要落库的历史必须无损**：凡是"要喂回内核"的数据，一律存原始 JSON，别自己挑字段。
7. **流式接口守三件套**：生成器里单独 `SessionLocal()`、落库放 `finally`、末尾补 `end` 帧；异常一律转成 `error` 帧，绝不静默断流。
8. **要暂停等人就造号码牌**：内核给完事件再调 handler，所以要先准备好 `Future`，再推帧给前端。
9. **会并发写同一份数据就加锁**：会话级用 `_RUNNING` 字典（抢锁失败 409，`finally` 释放）。
10. **只读面板走零 token**：能直接读文件/数据库就别问大模型；被 `@function_tool` 包过的函数用 `__wrapped__` 取原函数。
11. **密钥永不进前端**：出参只给掩码；日志里出现密钥要替换成 `***`。
12. **加数据库列要补迁移**：`create_all` 不会给已存在的表加列，必须在 `app/db/database.py` 的 `_migrate()` 里补一条 `ALTER TABLE ... ADD COLUMN`（只加列、不动数据）。
13. **测试必须隔离**：环境变量（`DB_URL` / `DATA_DIR` / `MCP_CONFIG_FILE`）要在 import app 之前设好；用假 `stream_turn` 替掉真模型；跑完用守卫断言检查真实 `data/` 没被改。
14. **前端验收用真浏览器**：纯前端问题（CSS、事件绑定）用接口测试发现不了，用 Playwright 驱动本机 Edge 点一遍。

---

## 阶段二运行方式（Web 外壳）

### 启动 Web 服务

双击 `start.bat`，或在本目录执行：

```bash
uv run uvicorn app.main:app --host 127.0.0.1 --port 8001
```

然后浏览器打开 `http://127.0.0.1:8001`（`/docs` 是自动生成的接口说明书，`/health` 是健康检查）。
本机 8000 端口被系统占用，所以默认用 8001；改端口要**同时**改 `.env` 里的 `WEB_PORT` 和 `start.bat`。

### 跑测试

双击 `test.bat`，或执行：

```bash
uv run pytest tests -v
```

测试用**假模型**替换真模型（零 token）、用**临时数据库与临时数据目录**（不碰 `data/`）、**不连 MCP**；
另有一条守卫断言：测试跑完若发现真实 `data/` 被改动，会直接报错。

### Web 外壳目录

```
app/
├── main.py        入口：lifespan 建表 + 连 MCP + 建团队；装路由；挂静态文件
├── config.py      Web 专属配置（端口 / SESSION_SECRET / DB_URL / 审批超时）
├── routers/       服务员：auth / chats / approvals / dashboard / knowledge
│                  （阶段三又加了 commands / models / web_sessions）
├── services/      厨师：users / chats / approvals / panels / team
│                  （阶段三又加了 model_configs / web_sessions）
├── schemas/       小票：dto.py（入参）/ vo.py（出参）
└── db/            仓库：models.py（三张表，阶段三变四张）/ database.py（连接 + 旧库补列）
static/index.html  单文件前端（登录 + 会话 + 流式聊天 + 审批弹窗 + 看板 + 上传 + 传图）
tests/             conftest.py（环境隔离 + 假模型）/ test_shell.py（39 条全链路用例）
```

### 阶段二已知取舍

- 待办 / 笔记 / 计划 / 长期记忆 / 知识库仍是**单用户**（所有账号共用 `data/`），多用户隔离留待后续（用 `ContextVar` 按 `user_id` 切目录）。
- 审批**不落库**：服务重启时挂起的审批会丢（此时流也一起没了，不会留下卡死的会话）。
- 不做审批的跨进程恢复；`SESSION_SECRET` 默认值仅供本地自用，正式部署必须换。

---

## 阶段三：体验精进（8 关）

> 阶段三的原则：**不推翻前两阶段，只做加法**。需要动内核时，只加"可选参数"——不传时行为与原来完全一致，命令行版本照常能用（有测试守着）。

### 第 1 关：看板每个板块都能点进去看详情

- **做了什么**：右侧看板 8 个板块的标题和每一条都能点，弹出详情窗口——笔记全文、技能全文（含完整 SOP 正文）、知识库某篇文档的全部切块（含章节面包屑、是否已向量化）。
- **新增接口**：`GET /api/dashboard/notes/{title}`、`GET /api/dashboard/skills/{name}`、`GET /api/dashboard/knowledge/{doc_id}`（都带 404 + 401）。
- **关键文件**：`app/services/panels.py`（3 个详情函数）、`app/routers/dashboard.py`、`static/index.html`（`#detailModal` + `openDetail()` / `addSection()` 升级）。
- **设计要点**：`addSection(title, lines, options)` 的 `lines` 每项可以是字符串，也可以是 `{text, onClick}`；`options.onOpen` 让标题可点。详情内容一律用 `textContent` 渲染（文件标题、笔记标题都是用户内容，不能当 HTML 执行）。
- **验收**：点板块标题和每一条都能看到详情；不存在的笔记 / 技能 / 文档回 404；没登录回 401。

### 第 2 关：AI 回答不再出现 `**`、`--`、`|` 这类符号

- **做了什么**：两道防线——内核提示词层要求模型别用 Markdown；前端显示层再把残留符号洗成人话。
- **关键文件**：新增 `resumaster/agents/style.py`（`OUTPUT_STYLE` + `with_output_style()`），5 个 agent 的 instructions 都包了一层；`static/index.html` 新增 `humanize()`。
- **设计要点**：
  - 数据库里存的仍是原文，只在显示层清洗——不破坏"无损落库"；
  - 流式时不能只洗增量（`**` 可能被切成两帧送到），必须攒全文再洗（`streamingRaw`）；
  - 用户自己说的话原样显示，不清洗；
  - 表格行 `| a | b |` 变成 `a：b`，分隔行整行删掉（连换行一起吃掉，否则会留空行）。
- **验收**：11 种符号清洗用例全过；符号被拆成两帧送达也能洗掉；历史气泡里 AI 内容已洗、用户内容原样。

### 第 3 关：输入框打 `/` 弹出联想

- **做了什么**：输入框上方浮层，打 `/` 弹出候选；↑↓ 选、Enter/Tab 补全、Esc 收起、鼠标可点。
- **候选来源**：6 个自带命令（`/help` `/skills` `/skill` `/home` `/new` `/dash`）+ 内核 `skills/` 目录里的技能（复用 `discover_skills()`）。
- **新增接口**：`GET /api/commands`、`POST /api/conversations/{id}/home`（把"谁在接待"清空，下一轮回总控主管）。
- **关键文件**：`app/services/commands.py`、`app/routers/commands.py`、`static/index.html`（`matchSlash()` / `renderSlash()` / `chooseSlash()` / `parseCommand()` / `runLocalCommand()`）。
- **设计要点**：
  - 自带命令只动界面或调一个小接口，不惊动大模型；
  - `/skill 技能名 补充说明` 发送时展开成"请先调用 load_skill(...)"的指令；气泡里仍显示你敲的原话；
  - 选 `/skill` 之后会接着列出技能名（两段式联想）；
  - 回车要分两种：输入框里已经是完整写法就直接执行，否则才补全——不然用户打全 `/help` 后要按两次回车。
- **验收**：浮层出现 / 过滤 / ↑↓ / 回车补全 / Esc / 鼠标点选 / `/help` 不发聊天请求 / `/skill` 展开成指令 / `/home` 生效，11 项全过。

### 第 4 关：在界面里自定义模型

- **做了什么**：右上角「模型设置」里增删改查模型配置，可设默认、测试连接；配了默认模型后整支团队都用它。
- **可配项**：显示名称、供应商（选了就自动填接口地址）、协议方式（Chat Completions / Responses）、接口地址、API Key、模型型号、思考强度（不设置 / minimal / low / medium / high / xhigh / max）、上下文窗口。
- **新增**：`model_configs` 表 + `/api/models`（`GET` / `POST` / `PUT` / `DELETE` / `POST {id}/default` / `POST {id}/test`）。
- **关键文件**：`app/db/models.py`、`app/schemas/dto.py`（`ModelConfigDTO`）、`app/schemas/vo.py`（`ModelConfigVO`）、`app/services/model_configs.py`、`app/routers/models.py`、`app/services/team.py`（`build_team()`）、`app/routers/chats.py`。
- **内核改动（可选参数）**：
  - `resumaster/llm.py` 的 `create_model(..., protocol=None)`：`"responses"` 走 `OpenAIResponsesModel`，不传仍是 Chat Completions；
  - 5 个 agent 工厂与 `create_team` 新增可选 `model` / `model_settings`；`model_settings` 为 `None` 时**干脆不传这个参数**，保持 SDK 默认行为。
- **设计要点**：
  - 思考强度包成 `ModelSettings(reasoning=Reasoning(effort=...))`，Chat Completions 下 SDK 会自动翻译成 `reasoning_effort`；
  - 上下文窗口按 60% 作为压缩阈值，自己先压一次并关掉内核的自动压缩（内核阈值写死在配置里）；
  - 团队是每次发消息现装配的（造几个 Agent 对象很快，MCP 连接复用开机时连好的）；
  - API Key 明文存库，但出参只有掩码；修改时留空表示沿用原来的；
  - 第一个配置自动成为默认；删掉默认会自动把剩下的顶上来。
- **验收**：增删改查 + 设默认 + 掩码 + 越权 404 + 校验 422 + 团队确实换成自定义模型（模型名、base_url、思考强度都对），浏览器 10 项全过。

### 第 5 关：联网工具

- **做了什么**：AI 能抓公开网页；需要登录的网站，你登录一次后它带着登录态读。
- **新增工具**（内核 `resumaster/tools/web.py`）：
  - `fetch_page(url, max_chars)`：抓公开网页正文；
  - `fetch_page_logged_in(url, site, max_chars)`：带登录态抓；
  - `list_web_sessions()`：列出已保存登录态的网站；
  - `login_and_save(site, login_url)`：给外壳用，打开看得见的浏览器让你登录并保存登录态。
- **新增接口**：`GET /api/web-sessions`、`POST /api/web-sessions/login`、`DELETE /api/web-sessions/{site}`。
- **登录态**：`data/web_sessions/<网站标识>.json`，只存浏览器 Cookie，**不存密码**，且 `data/` 在 `.gitignore` 里不会上传。
- **设计要点**：
  - 只认 `http` / `https`（`file://` 读硬盘一律拒绝）；
  - 同域名两次抓取至少隔 2 秒；单页最多 5 MB、最多等 20 秒；
  - 公开抓取放 `asyncio.to_thread` 里跑，否则 `requests` 会卡住整个事件循环；
  - Playwright 必须用 `async_api`（同步 API 在事件循环里会报错），优先驱动本机已装的 Edge / Chrome；
  - HTML → 纯文本用标准库 `html.parser` 自己实现，去掉脚本 / 样式 / head。
- **验收**：真抓 `https://example.com` 成功；非法网址被拒；没登录态时如实报错并提示怎么登录；浏览器里列表 / 登录校验 / 删除全过。

### 第 6 关：过程细节开关

- **做了什么**：聊天区右上角加勾选框「显示过程细节」，取消后收起工具调用 / 工具结果 / 团队交接 / 上下文压缩卡片，聊天区只剩"你问的"和"AI 答的"。
- **关键文件**：`static/index.html`（`.chat-head` + `.trace-toggle` + `.msg-list.hide-trace .trace:not(.error)`）。
- **设计要点**：
  - 报错卡片永远保留——出错不能被藏起来；
  - 选择存 `localStorage`，刷新页面、换账号都保持；
  - 卡片只是被收起、没被删掉，再勾上原样回来；
  - 触屏设备没有"鼠标移上去"，所以常显。
- **验收**：默认显示 / 取消后只剩问答且报错仍在 / 再勾上回来 / 刷新后保持 / 换账号保持，7 项全过。

### 第 7 关：会话置顶 / 改名 / 删除

- **做了什么**：左侧会话列表每行有三个按钮。
- **新增接口**：`POST /api/conversations/{id}/pin`（`{"pinned": true|false}`）、`PATCH /api/conversations/{id}`（改名）、`DELETE /api/conversations/{id}`。
- **关键文件**：`app/db/models.py`（`conversations.pinned`）、`app/db/database.py`（`_migrate()`）、`app/services/chats.py`（`set_pinned` / `rename_conversation` / `delete_conversation` / `is_running`）、`app/routers/chats.py`、`static/index.html`。
- **设计要点**：
  - 置顶的会话永远排最前（`ORDER BY pinned DESC, id DESC`）；
  - 删除会连聊天记录一起删（先删消息再删会话，不留孤儿）；
  - 正在回答中的会话不让删（409）——否则那一轮跑完会把消息写回一个已不存在的会话；
  - 按钮平时藏起来，鼠标移上去或该行被选中时出现；点按钮不会切换会话；
  - 删除当前会话时把右边聊天区清空。
- **验收**：默认顺序 / 悬停出按钮 / 置顶排最前 / 点按钮不切会话 / 取消置顶 / 改名 / 取消改名 / 取消删除 / 删除当前会话清空聊天区 / 刷新后仍在，10 项全过。

### 第 8 关：多模态传图

- **做了什么**：聊天框「传图」，文字 + 图片一起发给模型。
- **关键文件**：`app/schemas/dto.py`（`ChatDTO.images` + 校验）、`app/services/chats.py`（`_build_user_item()` / `_display_content()`）、`app/routers/chats.py`、`static/index.html`（`onPickImage` / `shrinkImage` / `renderImagePreview` / `makeBubble`）。
- **设计要点**：
  - 有图时 `content` 必须是内容块列表：`[{"type":"input_text",...},{"type":"input_image","image_url": dataURL}]`；SDK 会自动把 `input_image` 翻译成 Chat Completions 的 `image_url`（Responses 协议原生支持）；
  - 最多 4 张；只认内嵌 `data:image/...`；单张大小有上限；
  - 前端先把大图缩到 1024 像素并转 JPEG（省流量、省 token、省数据库）；
  - 只传图不写字会自动补一句"请看这张图片。"；
  - 历史气泡只显示"（附 N 张图片）"，原图留在 `item_json` 里但接口不返回（否则列表接口会被 base64 撑爆）。
- **验收**：浏览器 6 项全过；**两种协议都真机验证过模型能认出图片颜色**（Chat Completions 认出"红色"，Responses 认出"蓝色"）。

---

## 功能使用说明

### 聊天与流式

- 左侧新建 / 选择会话，右侧输入回车发送；回答逐字流式蹦出来。
- 聊天过程中会插入过程卡片：调用工具、工具结果、团队交接、上下文压缩、等待审批。
- 想清静点：取消勾选聊天区右上角的「显示过程细节」。

### 人工审批

AI 要做高风险操作（删待办、删记忆、覆盖已有笔记、飞书发消息/改文档等）时会自动暂停并弹窗：

- **同意** / **始终放行（本次对话）** / **拒绝**（可写修改意见，AI 会照着调整）；
- 15 分钟不响应自动拒绝；网页关掉自动拒绝；重复提交返回 409。

### 看板 + 知识库上传

右侧看板 8 个板块全部**零 token**（直接读本地文件/数据库，不问大模型）：团队、计划、待办、笔记、长期记忆、知识库、技能、外部 MCP。每个标题和条目都能点进去看详情。

上传知识库：选文件 → 「上传到知识库」。支持 `.md/.txt/.pdf/.docx/.csv/.tsv/.xlsx`，上限 20 MB，其它格式一律拦下。

### `/` 命令

| 命令 | 作用 |
|---|---|
| `/help` | 列出所有命令 |
| `/skills` | 列出全部技能 |
| `/skill 技能名 [补充说明]` | 让 AI 先加载这个技能再干活 |
| `/home` | 回到总控主管接待（取消上一轮的交接） |
| `/new` | 新建会话 |
| `/dash` | 刷新右侧看板 |

### 自定义模型

右上角「模型设置」：

- 可配：显示名称、供应商、协议方式、接口地址、API Key、模型型号、思考强度、上下文窗口；
- **配了默认模型后，整支团队都用它**；上下文超过窗口的 60% 会自动压缩早期对话；
- 「测试连接」会真发一句极短的话验证 Key 和接口；
- 没有任何自定义模型时，用内核 `.env` 里的默认模型。

### 联网工具

- 公开网页：直接让 AI"抓一下这个网址"（`fetch_page`）；
- 需要登录的页面：右上角「联网登录」→ 填网站标识和登录页网址 → 在弹出的浏览器里登录 → 关掉窗口；之后 AI 用 `fetch_page_logged_in` 带着登录态读；
- 不想让 AI 读某个网站了：回「联网登录」里点删除。

### 传图（多模态）

聊天框「传图」→ 选图 → 出现缩略图（点 × 可去掉）→ 发送。可以只发图不写字。
注意：**模型本身要支持视觉**才能看懂图；不支持会报错，换一个支持视觉的模型即可。

### 会话管理

鼠标移到会话上出现三个按钮：**置顶 / 取消置顶**、**改名**、**删除**（连聊天记录一起删，先弹确认）。

---

## 接口一览

| 分组 | 接口 |
|---|---|
| 鉴权 | `POST /api/auth/register\|login\|logout`、`GET /api/me` |
| 会话 | `GET/POST /api/conversations`、`GET /{id}/messages`、`POST /{id}/chat`（SSE）、`POST /{id}/home`、`POST /{id}/pin`、`PATCH /{id}`、`DELETE /{id}` |
| 审批 | `GET /api/approvals/pending`、`POST /api/approvals/{approval_id}` |
| 看板 | `GET /api/dashboard/{team,plan,todos,notes,memories,knowledge,skills,mcp}`、`GET /api/dashboard/notes/{title}`、`/skills/{name}`、`/knowledge/{doc_id}` |
| 知识库 | `POST /api/knowledge/upload` |
| 命令 | `GET /api/commands` |
| 自定义模型 | `GET/POST /api/models`、`PUT/DELETE /api/models/{id}`、`POST /api/models/{id}/default`、`POST /api/models/{id}/test` |
| 联网登录态 | `GET /api/web-sessions`、`POST /api/web-sessions/login`、`DELETE /api/web-sessions/{site}` |
| 运维 | `GET /health`、`GET /docs` |

---

## 运行方式

在 `ResuMaster` 目录下执行：

```bash
uv run python main.py
```

### 终端快捷指令
- `/team`：查看数字员工团队的分工、本地工具、外部 MCP 和交接关系
- `/mcp`：查看外部 MCP 连接协议（`stdio` / `streamable_http`）与自动发现的工具列表
- `/memory`：零费用查看 SQLite 长期记忆档案
- `/kb`：零费用查看个人知识库（已导入文档、切块数、向量模型状态）
- `/kb import`：把 `data/knowledge/`（含子目录）与 `data/notes/` 下的文档批量导入知识库（加 `--force` 可强制重切并重算向量，全程不消耗对话 token）
- `/plan`：零费用查看当前任务计划进度板
- `/skills`：零费用查看已安装的按需加载技能目录（输入 `/skills 技能名` 可预览完整 SOP；也可直接敲 `/resume-star`、`/jd-analysis`、`/mock-interview-rubric` 快捷触发对应技能）
- `/context`：零费用查看当前短期对话的轮数、消息项与估算 Token 占用
- `/compact`：立即将早期对话压缩为结构化摘要（保留最近 2 轮原文）
- `/home`：手动把当前对话切回「ResuMaster总控主管」
- `/clear`：清空当前对话的短期记忆并回到主管（长期记忆保留）
- `exit` / `退出`：结束本次对话

---

## 第 8 关 RAG 知识库使用说明

### 怎么放资料
把简历、面经、岗位 JD、技术文档放进 `ResuMaster/data/knowledge/`（也可以直接导入 `data/notes/` 里已有的笔记），然后：

```bash
uv run python main.py
# 启动后输入
/kb import
```

之后就可以直接问：「我简历里写了哪些项目经历？」「这份 JD 要求什么技能？」

### 检索管线
`切块 → 向量化入库 → 混合召回 → RRF 融合 → 重排 → 相关性闸门 → 引用溯源`

- **切块**：按 Markdown 标题分节（自动忽略代码块里的 `#` 注释）并保留完整面包屑（`文档标题 > 项目经历 > 智能体项目`），超长正文按段落 → 单行（保留列表/表格完整）→ 句子逐级切分并保留完整单元重叠
- **向量**：`BAAI/bge-m3`（1024 维），以 float32 BLOB 存在 `data/knowledge.sqlite`
- **关键词**：纯 Python BM25，中文按字符二元组切分（零依赖，术语/新词不会切错）
- **融合**：RRF 按名次合并两路召回，避免分数量纲不同导致的归一化问题
- **重排**：`BAAI/bge-reranker-v2-m3`（cross-encoder），输入带完整「文档标题 > 章节面包屑」
- **相关性闸门**：重排得分低于 `0.05` 的片段直接丢弃 —— 库里没有答案时会老实说「没有」，不会拿无关内容当引用

### 配置
向量化和重排默认复用共享 `.env` 里的 `SILICONFLOW_BASE_URL` / `SILICONFLOW_API_KEY`，也可以用 `EMBEDDING_*` / `RERANK_MODEL` 单独覆盖（详见 `.env.example`；把 `RERANK_MODEL` 置空可单独关闭重排）。
没配密钥不会报错，检索会自动降级为「纯关键词 + 本地启发式重排」；后续补配密钥后再次 `/kb import` 会自动补算向量。

> 支持格式：Markdown（`.md/.markdown`）、纯文本（`.txt/.text`）、PDF（`.pdf`，按页生成标题）、Word（`.docx`，按阅读顺序提取标题/段落/表格）、表格（`.csv/.tsv/.xlsx`，按工作表分节且每行自带列名，跨切块不丢表头）。旧版 `.doc/.xls` 请先另存为 `.docx/.xlsx`。

---

## 第 11 关 Skills 技能模块扩展说明

所有技能都放在 `ResuMaster/skills/<技能名>/SKILL.md`，无需改代码即可热插拔新增：

```markdown
---
name: my-custom-skill
description: 一句话说明这个技能用来干什么
triggers: 触发词1, 触发词2
---

# 技能完整操作规范（SOP）
这里写详细步骤、红线要求与输出模板……
```

放好后输入 `/skills` 即可看到新技能被自动发现，并在对话命中对应场景时按需加载。

---

## 测试与验收

- **单元 / 全链路**：`uv run pytest tests -q` → **39 条**，覆盖健康检查、注册登录登出、会话 CRUD 与越权、SSE 全事件、异常转 error 帧、审批三种结果、防重入锁、看板与详情、知识库上传、`/` 命令、自定义模型（含密钥掩码与越权）、联网工具、会话置顶/改名/删除、多模态传图。
- **零 token**：用假的 `stream_turn` 替换真模型，全程不联网调模型。
- **不碰真实数据**：临时数据库 + 临时 `DATA_DIR` + 不连 MCP；跑完有守卫断言检查真实 `data/` 零改动。
- **前端验收**：用 Playwright 驱动本机 Edge 在真浏览器里点一遍（纯前端问题用接口测试发现不了）。
- **真机验证**：涉及模型能力的地方（自定义模型、联网抓取、多模态传图）都真发过请求，确认接口真的认。

---

## 已知取舍与待办

- **数据仍是单用户**：待办 / 笔记 / 计划 / 长期记忆 / 知识库 / 联网登录态都读同一个 `data/`，所有账号看到同一份。后续用 `contextvars.ContextVar` 按 `user_id` 切到 `data/users/{user_id}/` 即可几乎零改动实现隔离。
- **审批不落库**：只在内存里，服务重启时挂起的审批会丢（此时流也一起没了，不会留下卡死的会话）。
- **`SESSION_SECRET` 默认值仅供本地自用**，正式部署必须换。
- **自定义模型的"上下文压缩摘要"仍由内核默认模型生成**（`compact_history` 内部的摘要模型没跟着换）。
- **"思考过程"没有单独传出来**：目前只推送模型的最终回答，思考内容被丢弃；所以「显示过程细节」开关里没有思考过程可看。
- **传图的历史记录不存图片本身**：历史气泡里只显示"（附 N 张图片）"，刷新后看不到原图（图在数据库的原始 JSON 里，但接口不返回）。
- **第 9 关护栏**（提示词注入拦截、敏感信息脱敏）仍暂缓。

---

## 避坑指南

1. **`.bat` 只能写 ASCII + CRLF**：中文注释、文件中间 `chcp`、Unix LF 换行三者叠加会让 cmd 把命令撕碎，表现为"服务没起来 / 浏览器无法访问此网站"。
2. **关服务后端口可能仍被占**：外层命令停了但 uvicorn 子进程残留；启动前先查端口（`Get-NetTCPConnection -LocalPort 8001`）。
3. **Playwright 不用下载浏览器**：本机连不上 `storage.googleapis.com`；用 `p.chromium.launch(channel="msedge")` 直接驱动已装的 Edge / Chrome。
4. **Playwright 同步 API 不能在事件循环里用**：联网工具必须是 `async` + `playwright.async_api`。
5. **CSS 同权重时后写的赢**：`.hidden { display: none }` 被后面的 `.modal { display: flex }` 覆盖，弹窗会永远显示且按钮无响应——已用 `!important` 修复。
6. **`TestClient` 不是真流式**：它把整个响应攒完才交付，所以测试里"等审批帧到达再决定"永远等不到——改成轮询 `GET /api/approvals/pending`。
7. **流式清洗不能只洗增量**：`**` 可能被切成两帧送到，必须攒全文再洗。
8. **老数据库不会自动长出新列**：`create_all` 遇到已存在的表直接跳过；加列要在 `_migrate()` 里补 `ALTER TABLE ... ADD COLUMN`（只加列、不动数据）。
9. **前端验收不能只靠 HTTP**：纯前端问题必须用真浏览器点一遍；`wait_for_function` 的条件要同时满足新旧两个特征，否则会读到旧画面。

更完整的交接信息（铁律、接口契约、每一关的踩坑记录）见 [HANDOFF.md](HANDOFF.md)。
