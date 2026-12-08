"""认证路由：注册、登录、登出、查自己。

服务员只做三件事：收 DTO 小票 → 喊 service 干活 → 用 VO 装盘返回。
不写业务逻辑，也不碰 SQL。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session as OrmSession

from app.config import settings
from app.db.database import get_db
from app.db.models import User
from app.schemas.dto import LoginDTO, RegisterDTO
from app.schemas.vo import OkVO, UserVO
from app.services import users as user_service

# Cookie 名字：浏览器里那张"通行证"就存在这个名字下面
COOKIE_NAME = "resumaster_session"

# prefix 是"网址前缀"：这个路由表里的接口都会自动带上 /api/auth
router = APIRouter(prefix="/api/auth", tags=["认证"])
# /api/me 不在 /api/auth 下面，所以单独开一个路由表
me_router = APIRouter(prefix="/api", tags=["认证"])


def _attach_session(response: Response, user_id: int) -> None:
    """把通行证写进 Cookie。

    httponly=True  ：网页里的 JS 读不到它（防脚本偷走通行证）
    samesite="lax" ：别的网站不能拿它发请求（防跨站伪造请求 CSRF）
    max_age        ：浏览器保存多少秒（和后端的过期时间保持一致）
    """
    response.set_cookie(
        COOKIE_NAME,
        user_service.issue_session_token(user_id),
        httponly=True,
        samesite="lax",
        max_age=settings.session_ttl,
    )


def current_user(request: Request, session: OrmSession = Depends(get_db)) -> User:
    """依赖：从 Cookie 里认出当前用户；认不出就回 401（"你没登录"）。

    后面几关的接口只要写 `user: User = Depends(current_user)`，
    就自动变成"必须登录才能访问"。
    """
    user_id = user_service.read_session_token(request.cookies.get(COOKIE_NAME))
    if user_id is None:
        raise HTTPException(status_code=401, detail="未登录或登录已过期")
    user = user_service.get_user(session, user_id)
    if user is None:
        # 通行证是真的，但数据库里这个用户已经没了（比如被删号）
        raise HTTPException(status_code=401, detail="用户不存在")
    return user


@router.post("/register", response_model=UserVO, summary="注册并自动登录")
def register(body: RegisterDTO, response: Response, session: OrmSession = Depends(get_db)):
    try:
        user = user_service.register(session, body.username, body.password)
    except ValueError as exc:
        # 厨师喊的"业务冲突"，在这里翻译成 409（Conflict：和已有数据冲突）
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    _attach_session(response, user.id)  # 注册完立刻发通行证 = 注册即登录
    return user


@router.post("/login", response_model=UserVO, summary="登录")
def login(body: LoginDTO, response: Response, session: OrmSession = Depends(get_db)):
    user = user_service.authenticate(session, body.username, body.password)
    if user is None:
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    _attach_session(response, user.id)
    return user


@router.post("/logout", response_model=OkVO, summary="登出")
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME)  # 通知浏览器把这张通行证撕掉
    return OkVO(detail="已退出登录")


@me_router.get("/me", response_model=UserVO, summary="当前登录用户")
def me(user: User = Depends(current_user)):
    # 依赖已经把"没登录"的情况拦掉了，能走到这里说明已经认出是谁
    return user
