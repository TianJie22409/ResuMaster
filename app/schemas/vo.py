"""VO（View Object）：后端 → 前端的"出参小票"。

它规定"前端能看到哪些字段"。好处有两个：
1. 密码哈希这类内部字段**在结构上就不可能**漏给前端（因为这里压根没写它）；
2. 前端有稳定的约定，以后后端改表结构不影响接口。
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class UserVO(BaseModel):
    """用户信息：只有编号和用户名，没有密码哈希。"""

    id: int
    username: str

    # from_attributes=True：允许直接把数据库里的 User 对象交给它转换
    # （否则 FastAPI 不知道该怎么把一个 ORM 对象变成 JSON）
    model_config = {"from_attributes": True}


class ConversationVO(BaseModel):
    """会话：给前端左侧列表用。"""

    id: int
    title: str
    pinned: bool
    created_at: datetime

    model_config = {"from_attributes": True}


class MessageVO(BaseModel):
    """消息：给前端画气泡用。

    只给"显示需要的"字段；item_json 原文是给内核还原历史用的，不发给前端。
    """

    id: int
    role: str
    content: str
    created_at: datetime

    model_config = {"from_attributes": True}


class ApprovalVO(BaseModel):
    """一条挂起的审批：给网页弹窗用。"""

    approval_id: str
    conversation_id: int
    tool: str
    agent: str
    arguments: str
    risk: str


class OkVO(BaseModel):
    """只表示"办成了"的一般回执。"""

    ok: bool = True
    detail: str | None = Field(default=None)


class ModelConfigVO(BaseModel):
    """自定义模型：给前端设置面板用。

    注意这里**没有 api_key 字段** —— 密钥在结构上就不可能漏给前端，
    只给一个掩码（比如 sk-12****abcd）让用户认得出是哪一把。
    """

    id: int
    name: str
    provider: str
    protocol: str
    base_url: str
    api_key_masked: str
    model: str
    reasoning_effort: str | None
    context_window: int
    is_default: bool
    created_at: datetime

    model_config = {"from_attributes": True}
