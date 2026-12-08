"""斜杠命令路由：前端输入框里打 / 时来要候选清单。

服务员只做三件事：收参数、取当前用户、调 service。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.db.models import User
from app.routers.auth import current_user
from app.services import commands as command_service

router = APIRouter(prefix="/api/commands", tags=["命令"])


@router.get("", summary="斜杠命令候选（自带命令 + 技能）")
def commands(user: User = Depends(current_user)):
    return command_service.list_commands()
