"""Web 外壳入口：开门营业。

它只做五件事：
1. 造一个 FastAPI 应用对象（相当于「这家店」本身）；
2. 规定"开门前要先做的准备"（lifespan：建表）；
3. 把各张路由表（routers/）装到应用上；
4. 把 static/ 文件夹挂到网上（让浏览器能下载网页文件）；
5. 定义首页和健康检查。

分层规矩（照抄样板）：main → routers → services → (db / 内核 resumaster)，依赖只往下走。
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import STATIC_DIR, settings
from app.db.database import init_db
from app.routers import (
    approvals,
    auth,
    chats,
    commands,
    dashboard,
    knowledge,
    models,
    web_sessions,
)
from app.services.team import team_lifespan

# 只借用内核的「读配置」函数（只读，不改内核）
from resumaster.config import get_settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    """lifespan = 店面的"开门前 / 关门后"。

    yield 之前 = 开门前的准备（建表 + 连 MCP + 装配团队）；
    yield 之后 = 关门后的清理（自动关掉所有 MCP 连接，不留僵尸进程）。
    """
    init_db()  # 把三张表建出来（已存在的不动）
    app.state.db_ready = True  # 在 app.state 上留个记号，/health 会来读

    # 连 MCP + 装配团队；走出 with 时 SDK 自动清理所有 MCP 连接
    async with team_lifespan(app):
        yield


# FastAPI(...) 就是创建这家店。title / description 会显示在 /docs 说明书页面上
app = FastAPI(
    title="ResuMaster 数字员工（Web 外壳）",
    description="个人求职与学习数字员工的 Web 产品外壳：FastAPI + SQLite + SSE，内核是 resumaster/。",
    version="0.2.0",
    lifespan=lifespan,
)

# 装路由表：把 auth.py 里的两组接口挂到应用上
app.include_router(auth.router)  # /api/auth/register | login | logout
app.include_router(auth.me_router)  # /api/me
app.include_router(chats.router)  # /api/conversations 及其 /messages、/chat
app.include_router(approvals.router)  # /api/approvals/pending 与 /api/approvals/{id}
app.include_router(dashboard.router)  # /api/dashboard/{team,plan,todos,notes,memories,knowledge,skills,mcp}
app.include_router(knowledge.router)  # /api/knowledge/upload
app.include_router(commands.router)  # /api/commands（输入框打 / 时的联想候选）
app.include_router(models.router)  # /api/models（界面里自定义模型）
app.include_router(web_sessions.router)  # /api/web-sessions（联网登录态）


@app.get("/health", tags=["运维"], summary="健康检查")
def health() -> dict:
    """健康检查：告诉外面「我活着、用哪个模型、有没有配 Key、账本在哪、建表没」。

    注意：只说「配了没有」，绝不把 API Key 本身返回出去，防止泄露。
    """
    # 问内核要模型配置。内核在没配 API Key 时会直接抛异常，
    # 这里接住它、降级成「没配」，免得整个服务起不来。
    try:
        kernel = get_settings()
        model = kernel.llm_model
        api_key_configured = bool(kernel.llm_api_key)
    except Exception:
        model = ""
        api_key_configured = False

    return {
        "ok": True,  # 服务活着
        "model": model,  # 当前对话模型名
        "api_key_configured": api_key_configured,  # 有没有配 API Key（不含 Key 本身）
        "db": settings.db_url,  # 数据库地址（账本放哪）
        # 建表是在 lifespan 里做的，所以这里读那个记号；没读到就说明还没开门
        "db_ready": getattr(app.state, "db_ready", False),
        # 团队人数（连上飞书 MCP 时是 5 人，否则 4 人）
        "team": len(getattr(app.state, "team", {})),
        # 真正连上的外部 MCP 数量
        "mcp": len(getattr(getattr(app.state, "mcp_manager", None), "active_servers", [])),
    }


# 把 static/ 文件夹挂到 /static 这个网址下：
# 浏览器访问 /static/xxx 就能拿到 ResuMaster/static/xxx 这个文件
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def index():
    """首页：直接把 static/index.html 这个文件送给浏览器。

    include_in_schema=False 表示「这个接口不用出现在 /docs 说明书里」，因为它只是给人看的页面。
    """
    return FileResponse(STATIC_DIR / "index.html")
