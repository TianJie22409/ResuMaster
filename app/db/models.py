"""数据库表定义：三张表就够——用户、会话、消息。

这里用的是 SQLAlchemy 的 ORM 写法，记住三句对应关系：
    Python 类   = 数据库里的一张表
    类属性      = 表里的一列
    一个对象    = 表里的一行

所以你不用手写 SQL，Python 里操作对象就等于操作数据库。

conversations / messages 这两张表第 3 关才真正用，
但现在一次建齐，避免以后"改表结构"（改表比建表麻烦得多）。
"""

from __future__ import annotations

import datetime as dt

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    """所有表的"共同祖先"。database.py 里的建表函数就靠它知道有哪些表。"""


class User(Base):
    """users 表：注册用户。"""

    __tablename__ = "users"

    # 主键：每行的唯一编号，数据库自动填 1、2、3……
    id: Mapped[int] = mapped_column(primary_key=True)
    # unique=True：不允许两个用户同名；index=True：按名字查时更快
    username: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    # 只存哈希，永远不存明文密码（哈希算法见 services/users.py）
    password_hash: Mapped[str] = mapped_column(String(200))
    # 注册时间。lambda 表示"每次新增一行时才调用"，不是启动时算一次
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=lambda: dt.datetime.now())


class Conversation(Base):
    """conversations 表：一次聊天（左边列表里的一个条目）。"""

    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(primary_key=True)
    # 外键：指向 users 表的 id 列。靠这一列才能做到"别人的会话你看不到"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    title: Mapped[str] = mapped_column(String(120), default="新的对话")
    # 上一轮结束时是谁在接待（存 Agent 的 name）。
    # 下一轮按这个名字从团队里把 Agent 找回来，这样"交接给面试导师"能跨轮生效；
    # 为空表示这是新会话，从总控主管开始接待。
    last_agent: Mapped[str | None] = mapped_column(String(60), nullable=True)
    # 是否置顶。置顶的会话在左侧列表里永远排在最前面。
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=lambda: dt.datetime.now())


class Message(Base):
    """messages 表：会话里的一条条记录。

    关键要求：必须能"无损还原"内核的对话历史。
    内核 done 事件给的 history 是一份 JSON 列表，但里面条目的"形状"并不统一：
        {"role": "user", "content": "..."}
        {"role": "assistant", "content": "", "tool_calls": [...]}
        {"type": "function_call", "call_id": "...", "name": "...", "arguments": "..."}
        {"type": "function_call_output", "call_id": "...", "output": "..."}
    用固定几列去装，一定会丢字段；所以这里"显示用的"和"还原用的"分开存：
        role / content —— 给网页画气泡用
        item_json      —— 这一条的原始 JSON 全文，第 4 关原样喂回内核
    """

    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    # 谁说的：user（用户）/ assistant（AI）/ tool（工具结果）/ tool_call（AI 要调工具）
    role: Mapped[str] = mapped_column(String(20))
    # 正文。Text 表示不限制长度（String(20) 那种是限长）
    content: Mapped[str] = mapped_column(Text, default="")
    # 这一条历史记录的原始 JSON 全文（字符串形式），保证一个字都不丢
    item_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=lambda: dt.datetime.now())


class ModelConfig(Base):
    """model_configs 表：用户在界面上自己配的"自定义模型"。

    每个用户可以有多个配置，其中一个被设为默认（is_default=True）；
    发消息时，如果这个用户有默认配置，整支团队就统一用它指定的模型与参数。

    安全约定：api_key 按用户要求**明文存库**，但**永远不回传前端**
    （出参里只有掩码，见 schemas/vo.py 的 ModelConfigVO）。
    """

    __tablename__ = "model_configs"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    # 显示名称：用户在列表里看到的名字，比如"我的 DeepSeek"
    name: Mapped[str] = mapped_column(String(60))
    # 供应商：MiniMax / DeepSeek / 硅基流动 / OpenAI / 自定义……（只是个标签）
    provider: Mapped[str] = mapped_column(String(40), default="自定义")
    # 协议方式：chat_completions（通用）或 responses（OpenAI 官方）
    protocol: Mapped[str] = mapped_column(String(20), default="chat_completions")
    # 接口地址（OpenAI 兼容网关的 base_url）
    base_url: Mapped[str] = mapped_column(String(300))
    # API Key：明文存库，永不回传前端
    api_key: Mapped[str] = mapped_column(String(300))
    # 模型型号：发给接口的 model 名字，比如 deepseek-chat
    model: Mapped[str] = mapped_column(String(120))
    # 思考强度：空表示不设置（交给模型默认）；否则是 minimal/low/medium/high/xhigh/max
    reasoning_effort: Mapped[str | None] = mapped_column(String(20), nullable=True)
    # 上下文窗口（token）：用来决定什么时候自动压缩早期对话
    context_window: Mapped[int] = mapped_column(Integer, default=128000)
    # 是不是这个用户的默认模型
    is_default: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=lambda: dt.datetime.now())
