"""数据库连接管理：引擎、会话工厂、建表、每个请求一个"取货窗口"。

SQLite 就是一个文件，零运维，适合本地自用。
以后想换成 Postgres 只需改 DB_URL，这里的业务代码一行都不用动。
"""

from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.config import settings
from app.db.models import Base

# 引擎（engine）：负责和数据库文件建立连接、复用连接。
# check_same_thread=False 是 SQLite 专用的开关：
# FastAPI 的流式响应会在不同线程里使用同一个连接，不关掉这个开关会直接报错。
engine = create_engine(
    settings.db_url,
    connect_args={"check_same_thread": False} if settings.db_url.startswith("sqlite") else {},
)

# 会话工厂（sessionmaker）：像一台"取货窗口制造机"。
# 每次调用 SessionLocal() 就开一个新窗口（Session），所有读写数据库的操作都通过它进行。
#   expire_on_commit=False：提交后对象属性不过期，避免"提交完再读属性就报错"
#   autoflush=False：        不自动把改动刷进数据库，由我们显式 commit，行为更可控
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


def _migrate() -> None:
    """给"已经存在的旧表"补上后来新增的列。

    为什么需要它：建表语句（create_all）遇到已存在的表会直接跳过，
    所以后来在 models.py 里加的列（比如 conversations.pinned）不会自动出现在老数据库里。
    这里只做"加列"这一种最安全的操作：不删列、不改类型、不动任何已有数据。
    """
    if not settings.db_url.startswith("sqlite"):
        return  # 只有 SQLite 需要这套补丁；换 Postgres 时用正规迁移工具

    with engine.begin() as connection:
        rows = connection.exec_driver_sql("PRAGMA table_info(conversations)").fetchall()
        columns = {row[1] for row in rows}  # 第 2 列是列名
        if "pinned" not in columns:
            connection.exec_driver_sql(
                "ALTER TABLE conversations ADD COLUMN pinned BOOLEAN NOT NULL DEFAULT 0"
            )


def init_db() -> None:
    """建表：把 models.py 里定义的表真正创建出来（已存在的表不会动），再给旧表补列。"""
    Base.metadata.create_all(engine)
    _migrate()


def get_db() -> Iterator[Session]:
    """FastAPI 依赖：每个请求开一个数据库窗口，响应结束后自动关闭。

    用法：在路由函数的参数里写 `session: Session = Depends(get_db)`，
    FastAPI 就会自动调用它，并把开好的窗口递给你。
    """
    session = SessionLocal()
    try:
        yield session  # 把窗口交给路由函数使用
    finally:
        session.close()  # 无论成功还是报错，都把窗口关上，绝不泄漏连接
