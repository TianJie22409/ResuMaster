"""联网登录态服务：把内核的"登录一次并存下登录态"能力包一层给路由用。

内核在 resumaster/tools/web.py 里已经写好了全部逻辑（存在哪、怎么存、怎么删），
这里只是照着"services 只写业务、不抛 HTTP 异常"的规矩转发一下。
"""

from __future__ import annotations

from typing import Any

from resumaster.tools.web import (
    delete_saved_session,
    list_saved_sessions,
    login_and_save,
)

# 登录窗口最多开多久（秒）。你登录完直接关掉浏览器就会提前结束。
LOGIN_TIMEOUT_SECONDS = 300


def list_sessions() -> dict[str, Any]:
    """已经保存了登录态的网站。"""
    items = list_saved_sessions()
    return {"count": len(items), "sessions": items}


async def start_login(site: str, login_url: str) -> dict[str, Any]:
    """打开一个看得见的浏览器让你手动登录，登录完把登录态存到本地。"""
    return await login_and_save(site, login_url, timeout_seconds=LOGIN_TIMEOUT_SECONDS)


def remove_session(site: str) -> bool:
    """删除某个网站的登录态；本来就没有返回 False。"""
    return delete_saved_session(site)
