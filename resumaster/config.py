"""整个项目的统一配置中心。

核心设计原则（借鉴 genshin-agent，并做了 Agent 专属化改造）：
1. 密钥绝不写进代码，全部从环境变量或 .env 文件读取；
2. 支持多层配置覆盖（优先级从高到低）：
   - 终端/进程环境变量
   - 本项目根目录的 .env
   - 可选共享密钥文件（通过环境变量或本地 .env 中的 AGENT_ENV_FILE 指定）
3. 配置名厂商中立（LLM_*），同时自动兼容常见的 MINIMAX_* / SILICONFLOW_* 字段，
   让你以后可以随时切换不同厂商的大模型，而不用改业务代码。
"""

import os
from functools import lru_cache
from pathlib import Path

from dotenv import dotenv_values
from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# 项目根目录：当前文件是 ResuMaster/resumaster/config.py，往上走两级就是 ResuMaster/
BASE_DIR = Path(__file__).resolve().parent.parent


def _resolve_env_files() -> tuple[Path, ...]:
    """按覆盖顺序返回要读取的 .env 文件列表（排在后面的覆盖前面的）。

    默认只读本项目根目录的 .env；如果进程环境变量或本项目 .env 里指定了
    AGENT_ENV_FILE（例如多项目共用一份密钥文件），则先加载共享文件再由本项目 .env 覆盖。
    """
    local_env = BASE_DIR / ".env"
    shared_raw = os.getenv("AGENT_ENV_FILE")
    if shared_raw is None and local_env.is_file():
        try:
            shared_raw = dotenv_values(local_env, encoding="utf-8").get("AGENT_ENV_FILE") or ""
        except OSError:
            shared_raw = ""

    files: list[Path] = []
    if shared_raw and shared_raw.strip():
        shared_path = Path(shared_raw.strip())
        try:
            if shared_path.is_file():
                files.append(shared_path)
        except OSError:
            pass
    files.append(local_env)
    return tuple(files)


class Settings(BaseSettings):
    # encoding="utf-8" 防止 Windows 下 .env 含中文注释时出现编码报错
    # extra="ignore" 表示 .env 里如果还有别的多余配置项，直接忽略不报错
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # ---- 大模型配置（OpenAI 兼容协议）----
    # AliasChoices 的意思是“起多个别名”：优先读 LLM_*，如果没填就自动去读 MINIMAX_*
    llm_base_url: str = Field(
        default="https://api.minimax.cn/v1",
        validation_alias=AliasChoices("LLM_BASE_URL", "MINIMAX_BASE_URL"),
    )
    llm_api_key: str = Field(
        min_length=1,
        validation_alias=AliasChoices("LLM_API_KEY", "MINIMAX_API_KEY"),
    )
    llm_model: str = Field(
        default="MiniMax-M3.1-Flash",
        validation_alias=AliasChoices("LLM_MODEL", "MINIMAX_MODEL"),
    )

    # ---- 本地数据目录（后面存待办、学习笔记、长期记忆都放这里）----
    data_dir: Path = Field(default=BASE_DIR / "data")

    # ---- 第 7 关：飞书 MCP 外部连接配置（可选，未填时优雅跳过，不影响本地功能）----
    feishu_app_id: str = Field(default="")
    feishu_app_secret: str = Field(default="")
    feishu_mcp_tools: str = Field(
        default="preset.im.default,preset.doc.default,preset.base.default"
    )
    feishu_mcp_url: str = Field(default="")
    mcp_config_file: Path = Field(default=BASE_DIR / "mcp_servers.json")

    # ---- 第 8 关：RAG 向量化与重排配置 ----
    # 为什么要单独配一套，而不是直接复用对话模型的 LLM_*？
    # 因为对话模型（MiniMax）的 embeddings 接口返回的不是 OpenAI 兼容格式，
    # 复用会导致拿不到向量；所以向量化和重排默认走硅基流动的 bge 系列模型。
    # 没配 KEY 时不会报错，检索会自动降级为「纯关键词 + 本地启发式重排」。
    embedding_base_url: str = Field(
        default="",
        validation_alias=AliasChoices("EMBEDDING_BASE_URL", "SILICONFLOW_BASE_URL"),
    )
    embedding_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("EMBEDDING_API_KEY", "SILICONFLOW_API_KEY"),
    )
    embedding_model: str = Field(
        default="BAAI/bge-m3",
        validation_alias=AliasChoices("EMBEDDING_MODEL"),
    )
    rerank_model: str = Field(
        default="BAAI/bge-reranker-v2-m3",
        validation_alias=AliasChoices("RERANK_MODEL"),
    )

    # ---- 第 10 关：上下文压缩配置（防止长对话撑爆 Token 与稀释注意力）----
    context_auto_compact: bool = Field(default=True)
    context_max_tokens: int = Field(default=12000, ge=1000)
    context_max_turns: int = Field(default=12, ge=3)
    context_keep_recent_turns: int = Field(default=4, ge=1)

    # ---- 第 11 关：技能模块按需加载目录（遵循 skills/<name>/SKILL.md 规范）----
    skills_dir: Path = Field(default=BASE_DIR / "skills")


# @lru_cache 用来缓存配置结果：整个程序运行期间只读取和检查一次 .env，后面直接复用
@lru_cache
def get_settings() -> Settings:
    return Settings(_env_file=_resolve_env_files())

