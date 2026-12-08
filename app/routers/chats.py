"""会话路由：我的会话列表、新建会话、看某个会话的历史消息。

服务员只做三件事：收参数、取当前用户、调 service。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session as OrmSession

from app.db.database import get_db
from app.db.models import User
from app.routers.auth import current_user
from app.schemas.dto import ChatDTO, PinDTO, RenameDTO
from app.schemas.vo import ConversationVO, MessageVO
from app.services import chats as chat_service
from app.services import model_configs as model_service
from app.services import team as team_service

# 这个路由表里的接口都自动带上 /api/conversations 前缀
router = APIRouter(prefix="/api/conversations", tags=["会话"])


@router.get("", response_model=list[ConversationVO], summary="我的会话列表")
def list_conversations(
    user: User = Depends(current_user),
    session: OrmSession = Depends(get_db),
):
    # Depends(current_user)：没登录根本进不来（门卫会回 401）
    return chat_service.list_conversations(session, user.id)


@router.post("", response_model=ConversationVO, summary="新建会话")
def create_conversation(
    user: User = Depends(current_user),
    session: OrmSession = Depends(get_db),
):
    return chat_service.create_conversation(session, user.id)


@router.post("/{conversation_id}/home", summary="回到总控主管接待（/home 命令）")
def go_home(
    conversation_id: int,
    user: User = Depends(current_user),
    session: OrmSession = Depends(get_db),
):
    # 越权防护同上：别人的会话 == 不存在
    if not chat_service.reset_receiver(session, user.id, conversation_id):
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"ok": True}


@router.post("/{conversation_id}/pin", summary="置顶 / 取消置顶")
def pin_conversation(
    conversation_id: int,
    body: PinDTO,
    user: User = Depends(current_user),
    session: OrmSession = Depends(get_db),
):
    if not chat_service.set_pinned(session, user.id, conversation_id, body.pinned):
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"ok": True}


@router.patch("/{conversation_id}", summary="给会话改名字")
def rename_conversation(
    conversation_id: int,
    body: RenameDTO,
    user: User = Depends(current_user),
    session: OrmSession = Depends(get_db),
):
    if not chat_service.rename_conversation(session, user.id, conversation_id, body.title):
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"ok": True}


@router.delete("/{conversation_id}", summary="删除会话（连同聊天记录）")
def delete_conversation(
    conversation_id: int,
    user: User = Depends(current_user),
    session: OrmSession = Depends(get_db),
):
    # 正在回答中的会话先不让删：否则那一轮跑完又会把消息写回一个已经不存在的会话
    if chat_service.is_running(conversation_id):
        raise HTTPException(status_code=409, detail="这个会话还在回答中，等它结束后再删")
    if not chat_service.delete_conversation(session, user.id, conversation_id):
        raise HTTPException(status_code=404, detail="会话不存在")
    return {"ok": True}


@router.get("/{conversation_id}/messages", response_model=list[MessageVO], summary="会话的历史消息")
def list_messages(
    conversation_id: int,
    user: User = Depends(current_user),
    session: OrmSession = Depends(get_db),
):
    # 关键一步：查会话时带上 user.id，别人的会话查不到
    conversation = chat_service.get_conversation(session, user.id, conversation_id)
    if conversation is None:
        # 统一回 404（"没有这个会话"），不回 403（那等于告诉对方"它存在"）
        raise HTTPException(status_code=404, detail="会话不存在")
    return chat_service.list_messages(session, conversation.id)


@router.post("/{conversation_id}/chat", summary="发消息，返回 SSE 流")
async def chat(
    conversation_id: int,
    body: ChatDTO,
    request: Request,
    user: User = Depends(current_user),
    session: OrmSession = Depends(get_db),
):
    """发一句话，服务器用 SSE 把回答一帧帧推回来。"""
    # 越权防护：不是你的会话 == 不存在
    conversation = chat_service.get_conversation(session, user.id, conversation_id)
    if conversation is None:
        raise HTTPException(status_code=404, detail="会话不存在")

    # 防重入锁：同一会话上一轮没跑完，第二条消息直接回 409
    if not chat_service.acquire_lock(conversation.id):
        raise HTTPException(status_code=409, detail="上一条消息还在处理中，请等它结束后再发")

    # 先把以前的历史读出来（用请求级的 session 读没问题）
    history = chat_service.load_history(session, conversation.id)

    # 团队：用户在界面上配了"默认模型"就整队换成他的模型；没配就用开机时那支默认队伍
    team = request.app.state.team
    context_window = None
    config = model_service.get_default(session, user.id)
    if config is not None:
        model, model_settings = model_service.build_runtime(config)
        team = team_service.build_team(
            request.app, model=model, model_settings=model_settings
        )
        context_window = config.context_window

    stream = chat_service.stream_chat(
        conversation.id,
        history,
        body.message,
        team,
        user.id,
        context_window=context_window,
        images=body.images,
    )

    # StreamingResponse：把生成器产出的每一帧**立刻**发给浏览器（这就是流式的关键）
    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",  # 别缓存
            "Connection": "keep-alive",  # 保持连接
            "X-Accel-Buffering": "no",  # 告诉 Nginx 之类的中间层别缓冲，否则流式会变成一次性返回
        },
    )
