"""DTO（Data Transfer Object）：前端 → 后端的"入参小票"。

它只管一件事：检查前端传过来的数据**格式对不对**（长度、有没有必填项）。
不合格的请求，FastAPI 会自动拦下并回 422，根本进不到业务代码里。

为什么要单独一个文件？为了把"校验"和"业务"分开：
以后改校验规则（比如密码最少 8 位）只动这里，不碰 services/。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator

# 一次最多带几张图
MAX_IMAGES = 4
# 单张图的 data URL 最多多少个字符（base64 会比原图大 1/3，200 万字符 ≈ 1.5 MB 原图）
MAX_IMAGE_CHARS = 2_000_000


class RegisterDTO(BaseModel):
    # Field(...) 里的参数就是校验规则
    username: str = Field(min_length=3, max_length=32, description="登录用户名")
    password: str = Field(min_length=6, max_length=64, description="明文密码，仅传输时可见")


class LoginDTO(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    password: str = Field(min_length=6, max_length=64)


class ChatDTO(BaseModel):
    """发消息：一句话 + 可选的几张图片（多模态）。"""

    message: str = Field(min_length=1, max_length=4000, description="这一轮用户说的话")
    images: list[str] = Field(
        default_factory=list,
        max_length=MAX_IMAGES,
        description="图片列表，每张都是 data:image/...;base64,... 这种内嵌格式",
    )

    @field_validator("images")
    @classmethod
    def _check_images(cls, value: list[str]) -> list[str]:
        """图片只认内嵌的 data URL，并且限制大小——不然数据库和 token 都会被撑爆。"""
        for url in value:
            if not url.startswith("data:image/"):
                raise ValueError("图片必须是 data:image/... 的内嵌格式")
            if len(url) > MAX_IMAGE_CHARS:
                raise ValueError("单张图片太大了，请先缩小到 1024 像素以内再传")
        return value


class ApprovalDTO(BaseModel):
    """提交审批结果。"""

    # Literal 表示"只能是这几个值之一"，写错会被自动拦下（422）
    action: Literal["approve", "always", "reject"] = Field(
        description="approve=同意 / always=本次对话始终放行 / reject=拒绝"
    )
    reason: str = Field(
        default="", max_length=500, description="拒绝时可附修改意见，会原样反馈给 AI"
    )


class PinDTO(BaseModel):
    """置顶 / 取消置顶一个会话。"""

    pinned: bool = Field(description="true=置顶，false=取消置顶")


class RenameDTO(BaseModel):
    """给会话改名字。"""

    title: str = Field(min_length=1, max_length=120, description="新的会话标题")


class ModelConfigDTO(BaseModel):
    """新增 / 修改一个自定义模型。

    字段名和前端表单一一对应；不合格的（比如协议写错、Key 为空）会被自动拦下回 422。
    """

    name: str = Field(min_length=1, max_length=60, description="显示名称")
    provider: str = Field(default="自定义", max_length=40, description="模型供应商（标签）")
    protocol: Literal["chat_completions", "responses"] = Field(
        default="chat_completions", description="协议方式"
    )
    base_url: str = Field(min_length=4, max_length=300, description="接口地址（OpenAI 兼容）")
    # 新增时必须填；修改时留空表示"沿用原来的 Key"（因为后端从不把 Key 回传前端）
    api_key: str = Field(default="", max_length=300, description="API Key（明文存库，不回传前端）")
    model: str = Field(min_length=1, max_length=120, description="模型型号")
    # 空字符串表示"不设置思考强度"，由模型自己决定
    reasoning_effort: Literal["", "minimal", "low", "medium", "high", "xhigh", "max"] = Field(
        default="", description="思考强度"
    )
    context_window: int = Field(
        default=128000, ge=1000, le=4000000, description="上下文窗口（token）"
    )
