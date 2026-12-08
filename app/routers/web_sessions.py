"""联网登录态路由：查看、登录一次、删除。

服务员只做三件事：收参数、取当前用户、调 service。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.db.models import User
from app.routers.auth import current_user
from app.services import web_sessions as service

router = APIRouter(prefix="/api/web-sessions", tags=["联网登录态"])


class LoginDTO(BaseModel):
    """要登录哪个网站。"""

    site: str = Field(min_length=1, max_length=60, description="网站标识，比如 boss、feishu")
    login_url: str = Field(min_length=4, max_length=300, description="登录页网址")


@router.get("", summary="已保存登录态的网站")
def list_sessions(user: User = Depends(current_user)):
    return service.list_sessions()


@router.post("/login", summary="打开浏览器登录一次并保存登录态")
async def login(body: LoginDTO, user: User = Depends(current_user)):
    # 这个接口会等你在浏览器里登录完（最多 5 分钟），所以是 async
    return await service.start_login(body.site.strip(), body.login_url.strip())


@router.delete("/{site}", summary="删除某个网站的登录态")
def remove(site: str, user: User = Depends(current_user)):
    if not service.remove_session(site):
        raise HTTPException(status_code=404, detail="这个网站还没有保存过登录态")
    return {"ok": True}
