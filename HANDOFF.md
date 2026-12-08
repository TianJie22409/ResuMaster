# ResuMaster 阶段交接文档（HANDOFF：从 Agent 本体进入 Web 产品外壳）

> **用途**：本文件用于新开聊天窗口无缝接手开发。**阶段一（`resumaster/` 核心 Agent 本体）已全部完工**；**阶段二（Web 产品化工程外壳）7 关也已全部完工并通过真机验收**，交接要点见**第 8 节**。第 6 节保留七关路线作为回顾。
>
> **重要历史（别重复踩坑）**：曾按旧规划做过一版 `server/` 外壳 1（提交 `8bcef90`，32/32 端到端测试通过），后按用户要求**整体回撤**（`git reset --hard cc6d2e3`，`server/` 与 `scripts/` 目录已删除，`pyproject.toml` / `uv.lock` 已还原）。现改为**学 `rebuilt_assisstant` 的样式**重做，外壳目录名用 `app/`、前端放 `static/`。如需找回旧版：`git reset --hard 8bcef90`（reflog 会过期，别拖太久）。

---

## 1. 项目基础信息与协作约定

- **本项目路径**：仓库根目录 `ResuMaster/`
- **阶段二主样板（只读参考，勿修改）**：`rebuilt_assisstant`（原神智能助手 Python 复刻版）
  - 学它的分层与风格：`app/main.py`（装路由 / 挂静态 / 建表 / `/health`）、`app/config.py`（三层配置）、`app/routers/`（只收参数 + 取当前用户 + 调 service）、`app/services/`（业务）、`app/schemas/`（`dto.py` 入参 / `vo.py` 出参）、`app/db/`（`models.py` 三张表 + `database.py`）、`static/index.html`（单文件前端：`fetch` + `ReadableStream`，按 `\n\n` 手动切 SSE 帧，按 JSON 里的 `type` 分支）、`tests/test_api.py`（假模型替换 + 临时数据库跑全链路）。
  - 鉴权是手写方案：密码 `PBKDF2 + 随机盐` 存哈希；登录发 **HMAC 签名 Cookie**（`uid + exp`，`HttpOnly + SameSite=Lax`）；不引 `fastapi-users` / JWT。
  - 它的流式收尾三件套：生成器里**单独开 DB session**（请求级依赖可能已回收，否则"刷新后历史没了"）、落库放 `finally`、末尾补 `end` 帧、异常一律转 `error` 事件而不是静默断流。
  - 它**没有**人工审批、**没有**防重入锁、**没有**看板与知识库上传，这三样我们必须自己补。
- **旧参考（可翻可不翻）**：`genshin-agent-py-main`（`Chats._running` 并发锁、SQLAlchemy SQLite WAL）。
- **目标业务场景**：个人求职与学习数字员工（围绕 AI Agent / 大模型实习求职场景，覆盖简历优化、JD 拆解、模拟面试、待办/笔记/计划、知识库检索与飞书协同）。
- **Git 当前基准**：分支 `master`；阶段一业务提交 `a5a669a`，阶段二从 `48405dd`（第 1 关）起逐关提交，用 `git log --oneline` 看最新即可；工作区应保持干净。
- **核心协作铁律（请新窗口务必遵守）**：
  1. **一关一关推进**：每次只做一个模块，遵循「大白话讲清设计 → 写代码 + 中文注释 → 真实端到端测试 → Git 存档 → 等用户确认后再进下一关」，不要一口气全写完；
  2. **新手友好沟通**：用户非计算机科班出身，讲解概念用通俗类比、结论先行、代码写清中文注释；
  3. **强解耦原则**：Web 外壳放进独立目录 `app/`（静态前端放 `static/`），**不要把 `SESSION_SECRET`、端口、CORS 等 Web 配置塞进 `resumaster/config.py`**，保证 `uv run python main.py` 命令行版永远能独立运行；
  4. **密钥与数据保护**：绝不打印、记录或提交任何 `.env` 中的 API Key / Secret；运行自动化测试时务必用临时 `DATA_DIR` / 临时数据库，**严禁污染或删除 `ResuMaster/data/` 下用户的真实数据**（待办、笔记、计划、`memory.sqlite`、`knowledge.sqlite`、5 份简历）。

---

## 2. 环境与依赖快照

- **包管理与 Python**：`uv` + Python `3.12`（`.venv` 在 `ResuMaster/.venv`），运行命令统一用 `uv run ...`。
- **已安装核心依赖**（见 `pyproject.toml`）：
  - `openai-agents>=0.0.15`（当前 `0.26.2`，底层 `openai==3.63.0`、`mcp==2.3.0`）
  - `pydantic-settings>=2.10.0`
  - `pypdf>=7.3.0`、`python-docx>=1.2.0`、`openpyxl>=3.1.5`、`requests>=2.34.2`（RAG 多格式文档解析与重排请求）
  - `prompt-toolkit>=3.0.53`（CLI 异步斜杠命令补全）
- **Web 外壳依赖（阶段二待装，装在 ResuMaster 自己的环境里，不影响内核）**：`fastapi`、`uvicorn`、`sqlalchemy>=2.0`、`python-dotenv`、`httpx`（测试用）。
- **三层配置与已验证模型**：
  - 配置优先级：环境变量 > `ResuMaster/.env` > 可选共享 `AGENT_ENV_FILE`。
  - 对话主模型：`MiniMax-M3.1-Flash`（`https://api.minimax.cn/v1`，OpenAI Chat Completions 兼容接口）。
  - RAG 向量与重排：硅基流动 `BAAI/bge-m3`（1024 维）+ `BAAI/bge-reranker-v2-m3`（复用 `SILICONFLOW_BASE_URL` / `SILICONFLOW_API_KEY`）。
  - 外部飞书 MCP：全局已装 `@larksuiteoapi/lark-mcp`（`0.5.1`），`ResuMaster/.env` 已配 `FEISHU_APP_ID` / `FEISHU_APP_SECRET`（注：飞书开放平台应用身份权限是否已发布需按用户实际配置）。
- **操作系统注意**：Windows PowerShell 5.1（不支持 `&&` / `||`，改用 `;`；系统执行策略禁止 `.ps1`，优先调用 `.cmd`/`.exe` 或直接 `uv run`）。
- **本机端口坑**：`8000` 被系统占用（`netstat` 查不到监听者，但绑定报 `WinError 10048`），Web 外壳默认用 **`8001`**。注意：`rebuilt_assisstant` 的服务可能正跑在 `8001`（启动命令：`.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001`），端口冲突时先停掉它或改用 `8002`。

---

## 3. 阶段一已完成能力地图（`resumaster/` 本体）

除 **第 9 关（输入/输出护栏 Guardrails）已按用户决定列为「日后可选扩展」暂缓** 外，其余所有核心模块均已完工、通过单测与真机在线联调：

| 关卡 | 模块路径 | 核心能力 |
|---|---|---|
| 第 0~1 关 | `resumaster/config.py`, `llm.py` | 3 层配置中心、厂商中立别名、`OpenAIChatCompletionsModel` + 关闭官方 tracing |
| 第 2 关 | `resumaster/tools/` | `get_current_time`、`get_model_info`、待办 CRUD（`data/todos.json` + 线程锁）、笔记读写（`data/notes/*.md` + 路径沙盒） |
| 第 3 关 | `resumaster/planning/` | Pydantic 结构化计划 `TaskPlan`/`PlanStep`（`data/plans.json` + 线程锁），Plan-and-Execute + 动态重规划 |
| 第 4 关 | `resumaster/agents/`, `runner.py` | 5 人团队（总控主管 + 规划专员 + 执行与资料专员 + 面试辅导导师 + 飞书协同专员），同时落地 `as_tool` 与双向 `handoffs`，流式运行层 `stream_turn()` |
| 第 5 关 | `resumaster/memory/` | SQLite WAL 长期记忆（`data/memory.sqlite`，`_open_db` 显式关连接），支持去重、重要度排序、全团队动态注入 `with_long_term_memory` 与开关 |
| 第 6 关 | `resumaster/hitl/` | 分级审批：`delete_todo`/`delete_memory`/`delete_knowledge_doc` 静态必拦，`save_note` 仅覆盖已有笔记时动态拦截，外部 MCP 写/发/删/改权限自动拦截；支持 `as_tool` 嵌套中断冒泡与拒绝纠偏 |
| 第 7 关 | `resumaster/mcp_client/`, `mcp_servers.json` | 配置驱动热插拔 MCP（支持 `stdio` & `streamable_http`），复用 SDK `MCPServerManager` 生命周期，接入飞书官方 MCP 18 个工具 |
| 第 8 关 | `resumaster/knowledge/` | 多格式入库（`.md/.txt/.pdf/.docx/.csv/.tsv/.xlsx`，`data/knowledge.sqlite` float32 BLOB），多级自然边界切块 + 混合召回（BM25 + bge-m3）+ RRF + cross-encoder 重排 + `0.05` 防幻觉闸门 + 引用溯源 |
| 第 10 关 | `resumaster/context/` | 厂商中立客户端上下文压缩：按完整轮次切分防拆散工具调用对、双阈值自动触发、滚动摘要合并单锚点、异常规则兜底、`/context` 与 `/compact` |
| 第 11 关 | `resumaster/skills/`, `skills/*/SKILL.md` | 渐进式披露技能包（`resume-star` / `jd-analysis` / `mock-interview-rubric`）：极简目录动态注入 + `load_skill` 按需加载 + 热插拔零代码扩展 |
| CLI 体验 | `main.py`, `resumaster/commands.py` | `prompt_toolkit` 异步单列 `/` 候选菜单，支持全部内置指令与动态 `/<技能名>` 快捷触发 |

---

## 4. Web 外壳可直接复用的核心接口契约

构建 Web 外壳时，**直接消费 `resumaster` 暴露的 Python 接口即可，尽量不要复制或重写内核逻辑**：

### 4.1 团队装配与 MCP 生命周期
```python
from agents.mcp import MCPServerManager
from resumaster.mcp_client import build_mcp_servers, format_mcp_status
from resumaster.agents import create_team

# 在 FastAPI lifespan 中统一启动和关闭 MCPServerManager（防止子进程泄漏）
configured_servers, skipped_notices = build_mcp_servers()
async with MCPServerManager(
    configured_servers,
    connect_timeout_seconds=45.0,
    cleanup_timeout_seconds=10.0,
    drop_failed_servers=True,
) as mcp_manager:
    coordinator, team = create_team(mcp_servers=list(mcp_manager.active_servers))
```

### 4.2 流式对话与统一事件流（天然适配 SSE）
核心入口：`resumaster/runner.py` 中的 `stream_turn(...)`：
```python
async def stream_turn(
    starting_agent: Agent,
    turn_input: str | list[Any],
    *,
    max_turns: int = 15,
    approval_handler: ApprovalHandler | None = None,
    auto_compact: bool = True,
) -> AsyncIterator[StreamEvent]:
```
已封装好的 9 种标准 `StreamEvent.kind`，几乎可以 1:1 映射为 SSE 帧：
- `context_compacted`：`{before_tokens, after_tokens, before_turns, after_turns, compacted_turns, used_fallback, reason, summary}`
- `agent_change`：`{from_agent, to_agent}`
- `tool_call`：`{agent_name, name, arguments}`
- `tool_output`：`{agent_name, output}`
- `handoff`：`{from_agent, to_agent}`
- `approval_required`：`{tool_name, agent_name, arguments, interruption}`
- `approval_resolved`：`{approved, tool_name, always_approve? / reason?}`
- `text_delta`：`{delta, agent_name}`
- `done`：`{final_output, last_agent, history}`

> **Web 端实现异步人工审批（HITL）的推荐方案**：
> - **方案 1（推荐，零改内核）**：在 `app/services/approvals.py` 维护一个 `dict[approval_id, asyncio.Future[ApprovalDecision]]`。`stream_turn` 的 `approval_handler` 收到中断时，生成 `approval_id`、通过 SSE 推给前端（含 `tool_name`、`risk_description`、`arguments`），然后 `await future` 挂起等待；用户在网页弹窗点「同意 / 始终放行 / 拒绝并附修改意见」时调用 `POST /api/approvals/{approval_id}`，唤醒 `future` 即可在同一条 SSE 流里无缝恢复执行！
>   - 注意：`approval_required` 事件是内核**先 yield 再调 handler**，所以外壳要在收到该事件时先造 `approval_id` + `Future`、推给前端，并把"当前这张号码牌"记下来给 handler 取用。
>   - 兜底：5 分钟无响应或网页断开 → 自动按拒绝处理；重复提交 → 拒绝。
> - **方案 2（进阶，如需跨进程/重启恢复）**：利用 SDK 的 `RunState.to_json()` / `RunState.from_json()` 持久化断点状态到数据库，前端点击后再开启新的 SSE 续跑（届时再对 `runner.py` 做小扩展）。

### 4.3 看板与管理面板的零费用直读接口
Web 侧边栏面板可直接调用以下现成函数（不消耗任何 LLM Token）：
- **团队与 MCP**：`team` 成员元数据、`await format_mcp_status(...)` / `mcp_manager.active_servers`
- **任务计划**：`resumaster.planning.get_latest_plan()`
- **待办与笔记**：`resumaster.tools.todos`、`resumaster.tools.notes`（这些是 `@function_tool` 包出来的 `FunctionTool`，**不能直接调用**；用 `list_todos.__wrapped__(status="all")` 取出帽子下面的原函数直接调，即可零 token 读数据）
- **长期记忆**：`resumaster.memory.query_memories()`, `clear_memories()`, `remove_memory()`, `set_memory_injection()`
- **知识库（RAG）**：`resumaster.knowledge.list_documents()`, `ingest_document()`, `delete_document()`, `retrieve()`（网页上传文件保存到 `data/knowledge/` 后直接调用 `ingest_document()` 入库；`resolve_source_path()` 会强制文件必须在 `data/` 沙盒内）
- **技能目录**：`resumaster.skills.discover_skills()`, `get_skill()`（支持网页端 `/` 命令提示与点击技能卡片）
- **上下文状态**：`resumaster.context.analyze_context(history)`, `compact_history(history, force=True)`

---

## 5. 架构避坑指南（必须牢记）

1. **MiniMax / OpenAI 兼容模型铁律**：
   - 必须继续使用 `OpenAIChatCompletionsModel` + `set_tracing_disabled(True)`；
   - 所有新增 `@function_tool` 必须带 `strict_mode=False`，`as_tool` / `handoff` 必须 `strict_json_schema = False`，handoff 工具名必须纯英文 ASCII，MCP Agent 必须保留 `mcp_config={"convert_schemas_to_strict": False}`。
2. **`history` 序列化与 `last_agent` 持久化**：
   - `done` 事件返回的 `history`（`streamed.to_input_list()`）是标准 JSON 可序列化的 list[dict]，可直接存 SQLite JSON 列；
   - `done` 事件返回的 `last_agent` 是 `Agent` 对象，**存数据库时存 `last_agent.name`（或角色 key，如 `"coordinator"` / `"coach"`）**，下一轮加载会话时从 `team` 字典还原对应的 `Agent` 实例！
3. **关于 `StreamEvent("approval_required")` 的序列化**：
   - 注意 `event.data["interruption"]` 是 `ToolApprovalItem` 对象，推送 SSE JSON 时不要直接 `json.dumps(event.data)`，要取出可序列化字段（`tool_name`、`agent_name`、`arguments`、`get_risk_description(tool_name)`、`approval_id`）。
4. **单用户内核 → 多用户隔离的平滑演进路线**：
   - 当前阶段一的 `todos.json` / `plans.json` / `notes/` / `memory.sqlite` / `knowledge.sqlite` 全部读取 `get_settings().data_dir`（单用户目录）。
   - 阶段二前几关先聚焦打通 FastAPI + 鉴权 + 持久化 + SSE + 审批 + 看板（直接复用单用户 `data/`）；
   - 多用户隔离放到后面：推荐用 Python `contextvars.ContextVar` 在 `resumaster/config.py` 提供 `get_active_data_dir()`（默认返回 `settings.data_dir`，Web 请求鉴权后按 `user_id` 切到 `data/users/{user_id}/`），即可**几乎零改动内核工具代码**实现完整的隔离。
5. **参考仓库的耦合坑不要照搬**：
   - 不要把 `SESSION_SECRET` / `AUTH_SECRET` 写进内核 `config.py`；
   - 不要让工具层反向依赖 FastAPI `Request` 或 Web ORM Session。
6. **Web 外壳的收尾三件套（照抄样板 `rebuilt_assisstant/app/services/chats.py`）**：
   - 流式生成器里**单独开数据库 session**（请求级依赖可能已回收，否则表现为"刷新后历史没了"）；
   - 落库放 `finally`（中途报错也不丢已产生的消息）；
   - 流末尾补一帧 `end`，异常一律转成 `error` 事件，**不能静默断流**。
7. **越权防护**：查会话必须带 `user_id` 过滤，否则改个 ID 就能读别人的会话。
8. **SSE 帧格式（与样板保持一致）**：只用 `data: {...}`，事件类型放 JSON 的 `type` 字段，不用 `event:` 名字；前端因此**不能用浏览器自带的 `EventSource`**，要用 `fetch` + `ReadableStream` 按 `\n\n` 切帧。
9. **建表放 `lifespan`**（样板是在 `import` 时建表，测试得抢着改环境变量）；我们的 `lifespan` 本来就要管 MCP，顺手一起做。
10. **单会话防重入锁必须有**：同一会话上一轮没跑完，第二条消息返回 `409`（样板没有这个锁，历史会被并发写乱）。

---

## 6. 阶段二推进顺序（7 关，与 `README.md` 同步）

每关流程固定：**大白话讲清设计 → 写代码 + 中文注释 → 真实测试 → Git 存档 → 等用户确认**。

**当前进度：7 关已全部完成（2026-12-07），下面保留路线作为回顾。**

1. **第 1 关：骨架、配置与健康检查**
   - 新增 `app/main.py`、`app/config.py`、`static/index.html`（先放个标题）、`start.bat`；
   - 配置加载顺序：环境变量 > 项目 `.env` > 可选共享 `AGENT_ENV_FILE`；端口默认 `8001`；
   - 接口：`GET /health`（ok / model / api_key_configured / db）；
   - 验收：打开 `http://127.0.0.1:8001` 看到页面，`/health` 返回 ok，`/docs` 可用。
2. **第 2 关：数据库三张表 + 注册登录**
   - 新增 `app/db/models.py`（`users` / `conversations` / `messages`）、`app/db/database.py`、`schemas/dto.py`、`schemas/vo.py`、`services/users.py`、`routers/auth.py`；
   - 接口：`POST /api/auth/register|login|logout`、`GET /api/me`；
   - 前端：登录 / 注册框；
   - 验收：注册即登录；登出后 `/api/me` 返回 401；数据库里密码是哈希不是明文。
3. **第 3 关：会话管理与历史落库**
   - 新增 `services/chats.py`、`routers/chats.py`（会话部分）；
   - 接口：`GET/POST /api/conversations`、`GET /api/conversations/{id}/messages`；
   - 前端：左侧会话列表 + 新建 + 点开看历史；
   - 验收：刷新页面历史还在；换账号看不到别人的会话；
   - 要点：`messages` 必须能**无损还原**内核历史（`history` 是 SDK 的 JSON 列表，`tool_calls` / `tool_call_id` 都要留）。
4. **第 4 关：SSE 流式对话（接内核 + MCP）**
   - `app/main.py` 的 `lifespan`：连 MCP + `create_team()`；`services/chats.py` 调 `resumaster.runner.stream_turn`；
   - 事件映射：`text` / `tool_start` / `tool_result` / `agent_switch` / `handoff` / `compacted` / `done` / `error` / `end`；
   - 前端：流式气泡 + 工具轨迹卡片；
   - 验收：字一个个蹦出来；刷新后历史还在；关闭服务后没有 MCP 僵尸进程。
5. **第 5 关：人工审批 + 防重入锁**
   - 新增 `services/approvals.py`（等候室 + Future）、`routers/approvals.py`；
   - 接口：`POST /api/approvals/{approval_id}`、`GET /api/approvals/pending`；
   - 前端：审批弹窗（同意 / 始终放行 / 拒绝并写意见）；
   - 验收：AI 要删待办 → 弹窗 → 拒绝 → **同一条流里继续跑完**；5 分钟无响应或网页关掉自动拒绝；重复提交被拒；并发第二条消息 409。
6. **第 6 关：看板面板 + 知识库上传**
   - 新增 `services/panels.py`、`routers/dashboard.py`、`routers/knowledge.py`；
   - 接口：`GET /api/dashboard/{team,plan,todos,notes,memories,knowledge,skills,mcp}`、`POST /api/knowledge/upload`；
   - 前端：侧边看板 + 上传按钮；
   - 验收：看板数据与命令行 `/team` `/plan` `/memory` `/kb` 一致；上传 `.md` 后知识库多一篇；`.exe` 被拦下。
7. **第 7 关：全链路测试与交付**
   - 新增 `tests/test_shell.py`（假模型 + 临时数据库）、更新 `start.bat` 与 `README.md`；
   - 验收：注册 → 建会话 → SSE 全事件 → 审批 → 落库 → 登出失效，全部通过且零 token、不碰真实数据。

---

## 7. 新窗口开场白模板（直接复制发送即可）

```text
请先阅读项目根目录的 HANDOFF.md，
了解 ResuMaster 阶段一已完成的 Agent 本体、阶段二的新规划（学 rebuilt_assisstant 的样式，分 7 关）
以及交接约束（内核 resumaster/ 一行不改、Web 配置不塞进内核配置、绝不碰 data/ 真实数据、端口用 8001）。

阅读完毕后，我们按一关一关的节奏做阶段二，现在从【第 1 关：骨架、配置与健康检查】开始。
我对于前后端设计是 0 基础，完全不懂，你要一边做一边教学，用最平实、小白都能看懂的语言讲解，
像教小孩说话一样。

要求：
1. 先用通俗的话跟我确认第 1 关的目录结构、每个文件的职责、接口和验收标准，我同意后再开始写代码；
2. 代码写清楚中文注释，每写完一块就讲给我听；
3. 真实测试通过后 Git 存档，然后停下来等我确认，再进下一关；
4. 严格遵守 HANDOFF 里的铁律和避坑指南。
```

---

## 8. 阶段二完工交接（2026-12-07 更新）

**状态：阶段二 7 关全部完成并通过真机验收；内核 `resumaster/` 全程一行未改。**

### 8.1 现在能做什么

- 双击 `start.bat`（或 `uv run uvicorn app.main:app --host 127.0.0.1 --port 8001`）启动 Web 外壳，浏览器打开 `http://127.0.0.1:8001`；
- 注册 / 登录（**用户名** + 密码；PBKDF2 哈希 + HMAC 签名 Cookie，`HttpOnly + SameSite=Lax`）；
- 会话列表、新建会话、历史消息（无损落库，刷新 / 重启后仍在）；
- SSE 流式对话：内核 9 种事件全部映射成帧（`text` / `tool_start` / `tool_result` / `agent_switch` / `handoff` / `compacted` / `approval_required` / `approval_resolved` / `done` / `error` / `end`）；
- 网页人工审批（同意 / 始终放行 / 拒绝并写意见），15 分钟超时自动拒绝，网页断开自动拒绝，重复提交 409；
- 防重入锁（同一会话并发第二条 → 409）；
- 零 token 看板 8 个面板 + 知识库网页上传（格式白名单 / 20 MB 上限 / 文件名清洗）；
- 自动化测试：`test.bat` 或 `uv run pytest tests -v`（16 条，零 token、临时库、不连 MCP、带"真实 `data/` 零改动"守卫）。

### 8.2 目录与分层

`main → routers → services → (db / 内核 resumaster)`，依赖只往下走。

- `app/main.py`：lifespan 建表 + 连 MCP + 建团队；装路由；挂静态文件
- `app/config.py`：Web 专属配置（端口 8001 / `SESSION_SECRET` / `DB_URL` / `APPROVAL_TIMEOUT` 默认 900 秒）
- `app/routers/`：auth / chats / approvals / dashboard / knowledge
- `app/services/`：users / chats / approvals / panels / team
- `app/schemas/`：dto.py（入参）/ vo.py（出参）
- `app/db/`：models.py（users / conversations / messages；**messages 用 `item_json` 存原始 JSON 保证无损**；conversations 有 `last_agent`）/ database.py
- `static/index.html`：单文件前端（三栏：会话 / 聊天 / 看板 + 审批弹窗）
- `tests/`：conftest.py（环境隔离 + 假 `stream_turn`）/ test_shell.py

### 8.3 已知取舍（别当成 bug）

1. **数据仍是单用户**：待办 / 笔记 / 计划 / 长期记忆 / 知识库都读 `get_settings().data_dir`，所有账号看到同一份。后续用 `contextvars.ContextVar` 切到 `data/users/{user_id}/` 即可几乎零改动实现隔离。
2. **审批不落库**：只在内存里。服务重启时挂起的审批会丢（此时流也一起没了，不会留下卡死的会话）。
3. **不做审批的跨进程恢复**（本文件 4.2 的"方案 2"）。
4. **登录账号是用户名**（不是邮箱），区分大小写、只去首尾空格。
5. **`SESSION_SECRET` 默认值是 `dev-only-change-me`**，正式部署必须换。

### 8.4 阶段二新踩的坑（务必记住）

1. **`.bat` 只能写 ASCII + CRLF**：中文注释（UTF-8）、文件中间 `chcp`、Unix LF 换行三者叠加会让 cmd 把命令撕碎，表现为"服务没起来 / 浏览器无法访问此网站"。`start.bat` / `test.bat` 都是纯英文注释 + CRLF。
2. **关服务后端口可能仍被占**：外层命令停了但 uvicorn 子进程残留。启动前先查 8001（`Get-NetTCPConnection -LocalPort 8001`）。
3. **`TestClient` 不是真流式**：它把整个响应攒完才交付。所以测试里"等审批帧到达再决定"永远等不到——改成轮询 `GET /api/approvals/pending`。
4. **Playwright 不用下载浏览器**：本机网络连不上 `storage.googleapis.com`；用 `p.chromium.launch(channel="msedge")` 直接驱动已装的 Edge / Chrome。
5. **CSS 同权重时后写的赢**：`.hidden { display: none }` 被后面的 `.modal { display: flex }` 覆盖，导致审批弹窗永远显示且按钮无响应——已用 `!important` 修复。
6. **前端验收不能只靠 HTTP**：纯前端问题（如上面的 CSS）用接口测试发现不了，必须用 Playwright 在真浏览器里点一遍。

---

## 9. 阶段三完工交接（2026-12-07 更新）

**状态：阶段三 8 关全部完成并通过真浏览器验收；`uv run pytest tests -q` 39 条全绿。**

### 9.1 八关各做了什么

| 关 | 提交 | 内容 |
|---|---|---|
| 1 | `c7cbfa7` | 看板每个板块 / 条目都能点进去看详情（笔记全文、技能全文、知识库切块） |
| 2 | `e2c1f90` | 去掉 AI 痕迹符号：内核提示词层 `agents/style.py` + 前端 `humanize()` 显示层清洗 |
| 3 | `a872220` | 输入框打 `/` 联想：新增 `GET /api/commands`、`POST /api/conversations/{id}/home` |
| 4 | `e6cb446` | 界面里自定义模型：`model_configs` 表 + `/api/models` + 设置弹窗 |
| 5 | `59bd867` | 联网工具：内核 `tools/web.py`（公开抓取 + 带登录态抓取）+ `/api/web-sessions` |
| 6 | `60aa635` | 聊天区「显示过程细节」开关：收起工具调用 / 结果 / 交接 / 压缩卡片，报错卡片保留，选择存 localStorage |
| 7 | `9e8f247` | 会话置顶 / 改名 / 删除：`conversations.pinned` 列 + 3 个接口 + `_migrate()` 给旧库补列 |
| 8 | `dc2b1d4` | 多模态传图：`ChatDTO.images` + `_build_user_item()` 拼 `input_text` / `input_image` 内容块 |

### 9.2 内核被批准改动的地方（全部是"可选参数"，不传即原行为）

1. `resumaster/agents/style.py`（新增）：`OUTPUT_STYLE` + `with_output_style()`，5 个 agent 的 instructions 都包了一层。
2. `resumaster/llm.py`：`create_model(..., protocol=None)`；传 `"responses"` 走 `OpenAIResponsesModel`，不传仍是 Chat Completions。
3. 5 个 agent 工厂 + `create_team`：新增可选 `model` / `model_settings`；`model_settings` 为 None 时**干脆不传这个参数**，保持 SDK 默认行为（CLI 不受影响，有测试守着）。
4. `resumaster/tools/web.py`（新增）：`fetch_page` / `fetch_page_logged_in` / `list_web_sessions` 三个工具 + `login_and_save()`（给外壳弹登录窗口用）；已挂给主管与执行专员。

### 9.3 阶段三新踩的坑（务必记住）

1. **流式清洗不能只洗增量**：`**` 可能被切成两帧送到，必须攒全文再洗（前端 `streamingRaw`）。
2. **联想浮层的回车要分两种**：输入框里已经是完整写法（比如打全了 `/help`）就直接执行，否则才补全——不然用户要按两次回车。
3. **Playwright 同步 API 不能在事件循环里用**：联网工具必须是 `async` + `playwright.async_api`，否则报 "It looks like you are using Playwright Sync API inside the asyncio loop"。
4. **公开抓取要放线程里跑**（`asyncio.to_thread`），否则 `requests` 会把整个事件循环卡住，审批轮询之类的请求会跟着卡。
5. **`humanize()` 删整行时要连换行一起吃掉**（正则末尾加 `\n?`），否则会留下空行。
6. **浏览器验收的 `wait_for_function` 条件要同时满足新旧两个特征**，否则会读到旧画面（"设为默认模型"那一步踩过）。
7. **老数据库不会自动长出新列**：`create_all` 遇到已存在的表会直接跳过，所以以后在 `models.py` 里加列，必须同时在 `app/db/database.py` 的 `_migrate()` 里补一条 `ALTER TABLE ... ADD COLUMN`（只加列、不动数据）。已在真实库的一份拷贝上验证过：补出 `conversations.pinned` 后，4 条会话 / 47 条消息 / 2 个用户一个字节没变。
8. **多模态要拼"内容块"而不是字符串**：有图时 `content` 必须是 `[{"type":"input_text",...},{"type":"input_image","image_url": dataURL}]`；SDK 会自动把 `input_image` 翻译成 Chat Completions 的 `image_url`（Responses 协议则原生支持）。两种协议都已真机验证模型能认出图片颜色。
9. **图片不能原样塞进历史接口**：历史气泡只显示"（附 N 张图片）"，原图留在 `messages.item_json` 里但接口不返回（否则列表接口会被 base64 撑爆）。

### 9.4 仍然待办

- 多用户数据隔离：待办 / 笔记 / 计划 / 长期记忆 / 知识库 / 联网登录态仍是单用户 `data/`。
- 自定义模型的"上下文压缩摘要"仍由内核默认模型生成（`compact_history` 内部的摘要模型没有跟着换）。
- "思考过程"没有单独传出来（内核只推送最终回答），所以过程细节开关里没有思考过程可看。
- 传图的历史记录不返回原图（刷新后只看到"（附 N 张图片）"）。
