"""自定义模型路由：界面里增删改查、设默认、测试连接。

服务员只做三件事：收参数、取当前用户、调 service。
注意：出参一律用 ModelConfigVO，API Key 绝不会回到前端。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session as OrmSession

from app.db.database import get_db
from app.db.models import User
from app.routers.auth import current_user
from app.schemas.dto import ModelConfigDTO
from app.schemas.vo import ModelConfigVO
from app.services import model_configs as service

router = APIRouter(prefix="/api/models", tags=["自定义模型"])


@router.get("", response_model=list[ModelConfigVO], summary="我的模型配置列表")
def list_models(
    user: User = Depends(current_user),
    session: OrmSession = Depends(get_db),
):
    return [service.to_vo(item) for item in service.list_configs(session, user.id)]


@router.post("", response_model=ModelConfigVO, summary="新增一个模型配置")
def create_model(
    body: ModelConfigDTO,
    user: User = Depends(current_user),
    session: OrmSession = Depends(get_db),
):
    try:
        config = service.create_config(session, user.id, body)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return service.to_vo(config)


@router.put("/{config_id}", response_model=ModelConfigVO, summary="修改模型配置")
def update_model(
    config_id: int,
    body: ModelConfigDTO,
    user: User = Depends(current_user),
    session: OrmSession = Depends(get_db),
):
    config = service.update_config(session, user.id, config_id, body)
    if config is None:  # 不存在或不属于你 → 统一 404
        raise HTTPException(status_code=404, detail="模型配置不存在")
    return service.to_vo(config)


@router.delete("/{config_id}", summary="删除模型配置")
def delete_model(
    config_id: int,
    user: User = Depends(current_user),
    session: OrmSession = Depends(get_db),
):
    if not service.delete_config(session, user.id, config_id):
        raise HTTPException(status_code=404, detail="模型配置不存在")
    return {"ok": True}


@router.post("/{config_id}/default", summary="设为默认模型")
def set_default(
    config_id: int,
    user: User = Depends(current_user),
    session: OrmSession = Depends(get_db),
):
    if not service.set_default(session, user.id, config_id):
        raise HTTPException(status_code=404, detail="模型配置不存在")
    return {"ok": True}


@router.post("/{config_id}/test", summary="测试连接")
async def test_model(
    config_id: int,
    user: User = Depends(current_user),
    session: OrmSession = Depends(get_db),
):
    config = service.get_config(session, user.id, config_id)
    if config is None:
        raise HTTPException(status_code=404, detail="模型配置不存在")
    return await service.test_connection(config)
