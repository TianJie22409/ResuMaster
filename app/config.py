"""Web 外壳专属配置：端口、会话密钥、数据库地址、审批超时。

铁律（来自 HANDOFF）：
1. 这里只放「Web 独有的东西」，绝不往内核 resumaster/config.py 里加字段；
2. 模型名、API Key、数据目录这些内核已经有的配置，这里不重复抄写，
   需要时直接去问内核的 get_settings()（只读），避免出现两份真相。

配置来源（优先级从高到低）：
1. 进程环境变量（比如测试时临时指定别的数据库，不改任何文件）
2. 本项目根目录的 .env
3. 可选共享密钥文件（通过环境变量或本地 .env 中的 AGENT_ENV_FILE 指定）
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

# 项目根目录：当前文件是 ResuMaster/app/config.py，往上走一级就是 ResuMaster/
BASE_DIR = Path(__file__).resolve().parent.parent

# 网页文件（HTML/CSS/JS）所在的文件夹
STATIC_DIR = BASE_DIR / "static"

try:
    from dotenv import dotenv_values, load_dotenv
except ImportError:  # pragma: no cover - 没装 python-dotenv 时退化成「只读环境变量」
    dotenv_values = None
    load_dotenv = None

_LOCAL_ENV_FILE = BASE_DIR / ".env"


def _resolve_shared_env_file() -> Path | None:
    """如果进程环境变量或本项目 .env 指定了 AGENT_ENV_FILE，则返回该可选共享密钥文件。"""
    raw = os.getenv("AGENT_ENV_FILE")
    if raw is None and dotenv_values is not None and _LOCAL_ENV_FILE.is_file():
        try:
            raw = dotenv_values(_LOCAL_ENV_FILE, encoding="utf-8").get("AGENT_ENV_FILE") or ""
        except OSError:
            raw = ""
    if not raw or not raw.strip():
        return None
    candidate = Path(raw.strip())
    try:
        return candidate if candidate.is_file() else None
    except OSError:
        return None


if load_dotenv is not None:
    # override=False 表示「先加载的优先」：
    # 先加载项目 .env，再加载可选共享文件 → 项目自己的值不会被共享文件覆盖
    _candidates = [_LOCAL_ENV_FILE]
    _shared = _resolve_shared_env_file()
    if _shared is not None:
        _candidates.append(_shared)
    for _candidate in _candidates:
        if _candidate.is_file():
            load_dotenv(_candidate, override=False)


def _env(key: str, default: str = "") -> str:
    """读一个环境变量；没设或设成空字符串时用默认值。"""
    value = os.getenv(key)
    return value if value not in (None, "") else default


# Web 外壳自己的数据库文件放在项目根目录（不是 data/，避免误伤真实数据）
# as_posix() 把 Windows 的反斜杠换成斜杠，SQLAlchemy 认这种写法
_DEFAULT_DB_URL = f"sqlite:///{(BASE_DIR / 'web.sqlite').as_posix()}"


# frozen=True：配置一旦生成就不许改，防止运行中被别的代码偷偷改掉
@dataclass(frozen=True)
class WebSettings:
    # ---- 服务端 ----
    # 本机 8000 被系统占用（拒绝绑定），所以默认用 8001
    host: str = _env("WEB_HOST", "127.0.0.1")
    port: int = int(_env("WEB_PORT", "8001"))

    # ---- 登录会话（第 2 关开始用）----
    # 签名 Cookie 用的密钥：正式部署必须换成随机长字符串，绝不能提交到 Git
    session_secret: str = _env("SESSION_SECRET", "dev-only-change-me")
    # 登录态有效期（秒），默认 7 天
    session_ttl: int = int(_env("SESSION_TTL", "604800"))

    # ---- 数据库（第 2 关开始用）----
    db_url: str = _env("DB_URL", _DEFAULT_DB_URL)

    # ---- 人工审批（第 5 关开始用）----
    # 审批弹窗最多等用户多久（秒），超时按「拒绝」处理。默认 15 分钟
    approval_timeout: int = int(_env("APPROVAL_TIMEOUT", "900"))


# 整个程序共用这一份配置
settings = WebSettings()
