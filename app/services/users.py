"""用户服务：密码哈希、签名通行证、注册与登录的业务。

"认证"听起来吓人，拆开只有三件事：
1. 密码只存哈希，永不存明文；
2. 登录成功后发一张"通行证"（这里是无状态的签名 Cookie，内容里带用户编号和过期时间）；
3. 每次请求校验通行证，认出是谁。

分层规矩：本文件属于"厨师层"，只写业务、**不抛 HTTP 异常**。
业务上的冲突（比如"这个用户名已被注册"）一律抛 ValueError，
由 routers/ 里的"服务员"翻译成 401 / 409 之类的状态码给前端。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time

from sqlalchemy import select
from sqlalchemy.orm import Session as OrmSession

from app.config import settings
from app.db.models import User

# PBKDF2 故意算很多轮：好人登录只慢一点点，坏人想一个个试密码就慢到没脾气
_PBKDF2_ITERATIONS = 120_000


# ================= 密码 =================
def hash_password(password: str) -> str:
    """把明文密码变成哈希字符串。

    格式：算法$轮数$盐$摘要 —— 把"怎么算的"一起存下来，以后换算法也能平滑升级。
    """
    # 随机盐：每个用户随机生成 16 字节的"调料"。
    # 就算两个人密码完全一样，掺了不同的盐，算出来的哈希也完全不同，
    # 坏人就没法拿一张"常见密码对照表"来反查。
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, _PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """校验密码：把输入的密码用同样方法再算一遍，看和存的是否一致。

    注意：哈希是**不可逆**的，所以不是"解密后比对"，而是"重算后比对"。
    """
    try:
        _, iterations, salt_hex, digest_hex = stored.split("$")
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode(), bytes.fromhex(salt_hex), int(iterations)
        )
        # compare_digest 是"恒定时间比较"：不管对错都花差不多的时间，
        # 防止坏人靠"猜对了一半就返回得快"来逐字节试（时序攻击）。
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        # 存的东西格式不对（比如老数据），一律当作密码错误
        return False


# ================= 通行证（签名 Cookie） =================
def _sign(body: str) -> str:
    """用只有服务器知道的密钥给内容算一个"防伪水印"（HMAC 签名）。"""
    return hmac.new(settings.session_secret.encode(), body.encode(), hashlib.sha256).hexdigest()


def issue_session_token(user_id: int) -> str:
    """签发通行证：内容（用户编号 + 过期时间） + 签名，中间用点号隔开。

    无状态的含义：服务器**不查表**就能确认"这是谁、过期没"。
    """
    payload = {"uid": user_id, "exp": int(time.time()) + settings.session_ttl}
    # base64 只是把 JSON 变成"网址安全的紧凑字符串"，不是加密（谁都能解开看内容）
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"{body}.{_sign(body)}"


def read_session_token(token: str | None) -> int | None:
    """验通行证：通过就返回用户编号，否则返回 None。

    要过三关：签名对不对、格式对不对、过期没。
    """
    if not token or "." not in token:
        return None
    body, sig = token.rsplit(".", 1)
    # 第 1 关：签名对不上 → 说明内容被人改过（或者根本不是我们发的）
    if not hmac.compare_digest(sig, _sign(body)):
        return None
    try:
        # base64 解码时要把刚才去掉的等号补回来（补几个由长度决定）
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    except (ValueError, json.JSONDecodeError):
        return None
    # 第 3 关：过期时间早于现在 → 作废
    if payload.get("exp", 0) < int(time.time()):
        return None
    return int(payload["uid"])


# ================= 业务 =================
def register(session: OrmSession, username: str, password: str) -> User:
    """注册新用户。用户名已存在时抛 ValueError（由路由翻译成 409）。"""
    username = username.strip()  # 去掉首尾空格，防止"alice "和"alice"算两个账号
    if len(username) < 3:
        raise ValueError("用户名至少需要 3 个字符")
    if session.scalar(select(User).where(User.username == username)) is not None:
        raise ValueError("该用户名已被注册")

    user = User(username=username, password_hash=hash_password(password))
    session.add(user)  # 放进"待提交"的篮子
    session.commit()  # 真正写进数据库文件
    return user


def authenticate(session: OrmSession, username: str, password: str) -> User | None:
    """登录校验：账号或密码不对都返回 None（不告诉对方到底是哪个错了，防试探）。"""
    user = session.scalar(select(User).where(User.username == username.strip()))
    if user is None or not verify_password(password, user.password_hash):
        return None
    return user


def get_user(session: OrmSession, user_id: int) -> User | None:
    """按编号取用户；不存在返回 None。"是否算未登录"由路由层判断并回 401。"""
    return session.get(User, user_id)
