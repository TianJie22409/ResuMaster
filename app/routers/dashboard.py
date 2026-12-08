"""看板路由：8 个只读接口，全部零 token。

服务员只做三件事：收参数、取当前用户、调 service。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request

from app.db.models import User
from app.routers.auth import current_user
from app.services import panels

router = APIRouter(prefix="/api/dashboard", tags=["看板"])


@router.get("/team", summary="团队成员")
def team(request: Request, user: User = Depends(current_user)):
    # 团队是开机时贴在 app.state 公告板上的
    return panels.team_panel(request.app.state.team)


@router.get("/plan", summary="当前任务计划")
def plan(user: User = Depends(current_user)):
    return panels.plan_panel()


@router.get("/todos", summary="待办清单")
def todos(user: User = Depends(current_user)):
    return panels.todos_panel()


@router.get("/notes", summary="笔记清单")
def notes(user: User = Depends(current_user)):
    return panels.notes_panel()


@router.get("/memories", summary="长期记忆")
def memories(user: User = Depends(current_user)):
    return panels.memories_panel()


@router.get("/knowledge", summary="知识库")
def knowledge(user: User = Depends(current_user)):
    return panels.knowledge_panel()


@router.get("/skills", summary="技能目录")
def skills(user: User = Depends(current_user)):
    return panels.skills_panel()


@router.get("/mcp", summary="外部 MCP 状态")
async def mcp(request: Request, user: User = Depends(current_user)):
    # mcp 面板要 await 内核的异步状态函数，所以这个路由是 async
    return await panels.mcp_panel(
        getattr(request.app.state, "mcp_manager", None),
        getattr(request.app.state, "skipped_notices", None),
    )


# ---------------- 详情（看板里点进去看） ----------------


@router.get("/notes/{title}", summary="笔记全文")
def note_detail(title: str, user: User = Depends(current_user)):
    data = panels.note_detail(title)
    if data is None:
        raise HTTPException(status_code=404, detail="笔记不存在")
    return data


@router.get("/skills/{name}", summary="技能全文")
def skill_detail(name: str, user: User = Depends(current_user)):
    data = panels.skill_detail(name)
    if data is None:
        raise HTTPException(status_code=404, detail="技能不存在")
    return data


@router.get("/knowledge/{doc_id}", summary="知识库文档详情（切块）")
def knowledge_detail(doc_id: int, user: User = Depends(current_user)):
    data = panels.knowledge_detail(doc_id)
    if data is None:
        raise HTTPException(status_code=404, detail="文档不存在")
    return data
