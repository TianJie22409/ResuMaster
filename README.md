# ResuMaster

基于 **OpenAI Agents SDK** 构建的多智能体个人求职与学习数字员工，提供 **命令行（CLI）** 与 **FastAPI Web 全栈** 两种运行形态。

## 核心能力

- **多智能体协同编排**：由 5 位专业智能体组成（总控主管、规划专员、执行与资料专员、面试辅导导师、飞书协同专员），同时落地 `agent.as_tool` 派活汇总与双向 `handoffs` 模拟面试交接。
- **零向量库混合检索 RAG**：基于 SQLite WAL + float32 BLOB 存储，支持 `.md / .txt / .pdf / .docx / .csv / .tsv / .xlsx` 多格式自然边界切块，打通「BM25 + `bge-m3` 混合召回 → RRF 融合 → Cross-Encoder 重排（`0.05` 相关性闸门）→ 引用溯源」。
- **记忆、上下文与技能工程**：
  - SQLite 分类长期记忆与动态系统提示词注入；
  - 厂商中立的客户端轮次级滚动上下文压缩（保护工具调用对完整性）；
  - 遵循 `skills/<name>/SKILL.md` 的渐进式按需技能加载（内置 `resume-star`、`jd-analysis`、`mock-interview-rubric`，支持热插拔扩展）。
- **人机协同审批（HITL）与外部 MCP**：基于 SDK `RunState` 实现静态/动态分级审批与嵌套中断恢复；配置驱动热插拔接入外部 MCP（`stdio` / `Streamable HTTP`），内置飞书官方 MCP 与公开/登录态联网抓取工具。
- **强解耦 Web 产品外壳**：FastAPI + SQLite + SSE 实时流式对话、用户鉴权、多会话管理（置顶/改名/删除）、零 Token 侧边实时看板、网页知识库上传、界面自定义多模型（Chat Completions / Responses 双协议）、多模态传图与 `/` 斜杠命令联想。

## 架构概览

```text
Browser (static/index.html)  ── fetch + SSE ──▶  FastAPI Shell (app/)
                                                      │
CLI Entry (main.py) ──────────────────────────────────┼──▶  Agent Core (resumaster/)
                                                      │       ├── agents / runner / llm
                                                      │       ├── knowledge (RAG) / memory / planning
                                                      │       ├── context / skills / hitl
                                                      │       └── mcp_client / tools
```

依赖严格单向向下：核心内核 `resumaster/` 不依赖 Web 框架或 ORM，命令行版与 Web 版均可独立运行。

## 快速开始

需要 Python 3.12+ 与 [uv](https://docs.astral.sh/uv/)。

```bash
# 1. 克隆并安装依赖
git clone https://github.com/TianJie22409/ResuMaster.git
cd ResuMaster
uv sync

# 2. 创建本地环境变量配置并填入你的大模型 API Key（.env 已被 .gitignore 忽略）
cp .env.example .env    # Windows PowerShell: Copy-Item .env.example .env

# 3. 启动 Web 版（默认监听 http://127.0.0.1:8001，Windows 也可双击 start.bat）
uv run uvicorn app.main:app --host 127.0.0.1 --port 8001
```

如需仅体验命令行版（支持 `/` 交互式命令与技能补全）：

```bash
uv run python main.py
```

## 目录结构

```text
ResuMaster/
├── main.py              # 命令行版入口
├── resumaster/          # Agent 核心内核（多智能体 / 流式运行 / RAG / 记忆 / 规划 / 审批 / 压缩 / 技能 / MCP）
├── app/                 # Web 产品外壳（FastAPI 路由 / 业务服务 / DTO-VO / SQLite 持久化）
├── static/index.html    # 单文件 Web 前端（会话 / 流式聊天 / 审批弹窗 / 实时看板 / 模型与联网设置）
├── skills/              # 可热插拔求职技能 SOP（SKILL.md）
├── tests/               # 39 条隔离全链路自动化测试（假模型 + 临时库，零 Token）
├── mcp_servers.json     # 外部 MCP 声明式配置（密钥通过环境变量注入）
└── .env.example         # 环境变量配置模板
```

## 运行测试

```bash
uv run pytest tests -v
```

测试使用假模型与临时数据库/数据目录隔离运行，不消耗 Token，也不会改动本地 `data/` 数据。
