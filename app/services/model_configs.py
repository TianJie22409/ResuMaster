"""自定义模型服务：增删改查、设默认、把配置变成内核能用的模型对象、测试连接。

三条规矩：
1. 越权防护：任何"按 id 取配置"都必须带上 user_id，别人的配置对你来说就是不存在；
2. API Key 明文存库（用户要求），但**永远不回传前端**，出参只给掩码；
3. 本文件只写业务，不抛 HTTP 异常；"配置不存在"统一返回 None，由 routers/ 翻译成 404。
"""

from __future__ import annotations

from typing import Any

from agents import ModelSettings
from openai import AsyncOpenAI
from openai.types.shared import Reasoning
from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from app.db.models import ModelConfig
from app.schemas.dto import ModelConfigDTO
from app.schemas.vo import ModelConfigVO
from resumaster.llm import create_model

# 上下文窗口用到多少时触发自动压缩（留 40% 给系统提示词、工具定义和本轮回答）
COMPACT_RATIO = 0.6


def mask_key(key: str) -> str:
    """把 API Key 变成掩码：只留头 4 位和尾 4 位，中间用 **** 顶替。"""
    if not key:
        return ""
    if len(key) <= 8:  # 太短的 Key 全打码，免得等于直接泄露
        return "*" * len(key)
    return f"{key[:4]}****{key[-4:]}"


def to_vo(config: ModelConfig) -> ModelConfigVO:
    """数据库对象 → 前端能看的出参（Key 只给掩码）。"""
    return ModelConfigVO(
        id=config.id,
        name=config.name,
        provider=config.provider,
        protocol=config.protocol,
        base_url=config.base_url,
        api_key_masked=mask_key(config.api_key),
        model=config.model,
        reasoning_effort=config.reasoning_effort,
        context_window=config.context_window,
        is_default=config.is_default,
        created_at=config.created_at,
    )


# ================= 查 =================
def list_configs(session: OrmSession, user_id: int) -> list[ModelConfig]:
    """某个用户的全部模型配置（默认的排最前，其次按创建时间）。"""
    stmt = (
        select(ModelConfig)
        .where(ModelConfig.user_id == user_id)
        .order_by(ModelConfig.is_default.desc(), ModelConfig.id)
    )
    return list(session.scalars(stmt))


def get_config(session: OrmSession, user_id: int, config_id: int) -> ModelConfig | None:
    """按 id 取配置，但必须属于这个用户。"""
    stmt = select(ModelConfig).where(
        ModelConfig.id == config_id, ModelConfig.user_id == user_id
    )
    return session.scalar(stmt)


def get_default(session: OrmSession, user_id: int) -> ModelConfig | None:
    """这个用户的默认模型配置；没有就返回 None（那就用内核配置中心的默认模型）。"""
    stmt = select(ModelConfig).where(
        ModelConfig.user_id == user_id, ModelConfig.is_default.is_(True)
    )
    return session.scalar(stmt)


# ================= 改 =================
def _clear_default(session: OrmSession, user_id: int) -> None:
    """把这个用户的所有配置都取消默认（设默认前先清场，保证只有一个默认）。"""
    for item in list_configs(session, user_id):
        if item.is_default:
            item.is_default = False
    session.flush()


def create_config(session: OrmSession, user_id: int, dto: ModelConfigDTO) -> ModelConfig:
    """新增一个配置。第一个配置自动成为默认；新增时必须填 API Key。"""
    if not dto.api_key.strip():
        raise ValueError("新增模型必须填写 API Key")

    # 第一个配置自动当默认；否则保持现有的默认不变
    first_one = not list_configs(session, user_id)
    if first_one:
        _clear_default(session, user_id)

    config = ModelConfig(
        user_id=user_id,
        name=dto.name.strip(),
        provider=dto.provider.strip() or "自定义",
        protocol=dto.protocol,
        base_url=dto.base_url.strip(),
        api_key=dto.api_key.strip(),
        model=dto.model.strip(),
        reasoning_effort=dto.reasoning_effort or None,
        context_window=dto.context_window,
        is_default=first_one,
    )
    session.add(config)
    session.commit()
    return config


def update_config(
    session: OrmSession, user_id: int, config_id: int, dto: ModelConfigDTO
) -> ModelConfig | None:
    """修改配置；api_key 留空表示沿用原来的。配置不存在返回 None。"""
    config = get_config(session, user_id, config_id)
    if config is None:
        return None

    config.name = dto.name.strip()
    config.provider = dto.provider.strip() or "自定义"
    config.protocol = dto.protocol
    config.base_url = dto.base_url.strip()
    if dto.api_key.strip():  # 只有真填了新 Key 才覆盖
        config.api_key = dto.api_key.strip()
    config.model = dto.model.strip()
    config.reasoning_effort = dto.reasoning_effort or None
    config.context_window = dto.context_window
    session.commit()
    return config


def delete_config(session: OrmSession, user_id: int, config_id: int) -> bool:
    """删除配置；删掉的正好是默认的话，自动把剩下的第一个顶上来。"""
    config = get_config(session, user_id, config_id)
    if config is None:
        return False

    was_default = config.is_default
    session.delete(config)
    session.commit()

    if was_default:
        remaining = list_configs(session, user_id)
        if remaining:
            remaining[0].is_default = True
            session.commit()
    return True


def set_default(session: OrmSession, user_id: int, config_id: int) -> bool:
    """把某个配置设为默认（其余自动取消默认）。"""
    config = get_config(session, user_id, config_id)
    if config is None:
        return False
    _clear_default(session, user_id)
    config.is_default = True
    session.commit()
    return True


# ================= 变成内核能用的东西 =================
def build_runtime(config: ModelConfig) -> tuple[Any, ModelSettings | None]:
    """把一条配置变成（模型对象, 模型参数）。

    模型对象交给内核的 create_team(model=...)；
    思考强度包成 SDK 的 ModelSettings(reasoning=Reasoning(effort=...))，
    Chat Completions 协议下 SDK 会自动把它翻译成 reasoning_effort 参数。
    """
    model = create_model(
        model=config.model,
        base_url=config.base_url,
        api_key=config.api_key,
        protocol=config.protocol,
    )
    settings = None
    if config.reasoning_effort:
        settings = ModelSettings(reasoning=Reasoning(effort=config.reasoning_effort))
    return model, settings


def compact_threshold(context_window: int) -> int:
    """上下文窗口 → 触发自动压缩的 token 阈值。"""
    return max(1000, int(context_window * COMPACT_RATIO))


async def test_connection(config: ModelConfig) -> dict[str, Any]:
    """发一句极短的"hi"试试能不能通（花不了几个 token）。

    失败时把错误里可能夹带的 Key 换成 ***，免得密钥跑到日志或界面上。
    """
    client = AsyncOpenAI(
        base_url=config.base_url, api_key=config.api_key, timeout=20.0, max_retries=0
    )
    try:
        async with client:
            if config.protocol == "responses":
                await client.responses.create(
                    model=config.model, input="hi", max_output_tokens=16
                )
            else:
                await client.chat.completions.create(
                    model=config.model,
                    messages=[{"role": "user", "content": "hi"}],
                    max_tokens=1,
                )
        return {"ok": True, "detail": f"连接成功，模型 {config.model} 可以正常使用。"}
    except Exception as exc:  # noqa: BLE001 - 任何网络/鉴权错误都要如实告诉用户
        message = str(exc).replace(config.api_key, "***")
        return {"ok": False, "detail": f"连接失败：{message}"}
