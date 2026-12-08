"""长期记忆存储层（基于 Python 标准库 sqlite3，零额外依赖）。

为什么这一关从 JSON 升级到 SQLite？
1. 长期记忆会越攒越多，数据库支持按分类、关键词、重要度快速检索和排序；
2. SQLite 就是一个本地单文件（ResuMaster/data/memory.sqlite），零配置，已在 .gitignore 里保护；
3. 顺便提前熟悉关系型数据库表结构，为将来阶段二升级到 SQLAlchemy 打基础。
"""

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from resumaster.config import get_settings

MemoryCategory = Literal["profile", "preference", "progress", "fact"]

CATEGORY_LABELS: dict[str, str] = {
    "profile": "个人画像",
    "preference": "交流偏好",
    "progress": "学习/求职进展",
    "fact": "重要事实",
}

_MEMORY_LOCK = threading.Lock()


class MemoryItem(BaseModel):
    """单条长期记忆的结构化模型。"""

    id: int
    category: MemoryCategory = Field(default="fact")
    content: str
    tags: str = ""
    importance: int = Field(default=3, ge=1, le=5)
    created_at: str
    updated_at: str


def _db_path() -> Path:
    data_dir = get_settings().data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "memory.sqlite"


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path(), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL,
            content TEXT NOT NULL,
            tags TEXT NOT NULL DEFAULT '',
            importance INTEGER NOT NULL DEFAULT 3,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    return conn


@contextmanager
def _open_db() -> Iterator[sqlite3.Connection]:
    """统一管理线程锁、事务提交/回滚与连接关闭，防止 Windows 下遗留 SQLite 文件句柄。"""
    with _MEMORY_LOCK:
        conn = _connect()
        try:
            with conn:
                yield conn
        finally:
            conn.close()


def _row_to_item(row: sqlite3.Row) -> MemoryItem:
    return MemoryItem(
        id=row["id"],
        category=row["category"],
        content=row["content"],
        tags=row["tags"],
        importance=row["importance"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def add_or_update_memory(
    content: str,
    *,
    category: MemoryCategory = "fact",
    importance: int = 3,
    tags: str = "",
) -> tuple[MemoryItem, bool]:
    """写入一条长期记忆（内容完全一致时自动去重并更新，返回 (记忆项, 是否新建)）。"""
    cleaned = content.strip()
    cleaned_tags = tags.strip()
    clamped_importance = max(1, min(5, importance))
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    with _open_db() as conn:
        existing = conn.execute(
            "SELECT * FROM memories WHERE content = ? AND category = ? LIMIT 1",
            (cleaned, category),
        ).fetchone()
        if existing is not None:
            merged_tags = cleaned_tags or existing["tags"]
            new_importance = max(existing["importance"], clamped_importance)
            conn.execute(
                "UPDATE memories SET tags = ?, importance = ?, updated_at = ? WHERE id = ?",
                (merged_tags, new_importance, now, existing["id"]),
            )
            row = conn.execute("SELECT * FROM memories WHERE id = ?", (existing["id"],)).fetchone()
            return _row_to_item(row), False

        cursor = conn.execute(
            """
            INSERT INTO memories (category, content, tags, importance, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (category, cleaned, cleaned_tags, clamped_importance, now, now),
        )
        row = conn.execute("SELECT * FROM memories WHERE id = ?", (cursor.lastrowid,)).fetchone()
        return _row_to_item(row), True


def query_memories(
    *,
    query: str = "",
    category: str = "",
    limit: int = 20,
) -> list[MemoryItem]:
    """按关键词和分类检索长期记忆（按重要度降序 + 最近更新降序）。"""
    clauses: list[str] = []
    params: list[object] = []

    if category.strip():
        clauses.append("category = ?")
        params.append(category.strip())

    # 支持空格分隔的多关键词匹配，任意命中 content 或 tags 即召回
    keywords = [word.strip() for word in query.split() if word.strip()]
    if keywords:
        kw_clauses = ["(content LIKE ? OR tags LIKE ?)" for _ in keywords]
        clauses.append("(" + " OR ".join(kw_clauses) + ")")
        for kw in keywords:
            like = f"%{kw}%"
            params.extend([like, like])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"""
        SELECT * FROM memories
        {where_sql}
        ORDER BY importance DESC, updated_at DESC, id DESC
        LIMIT ?
    """
    params.append(limit)

    with _open_db() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_item(row) for row in rows]


def remove_memory(memory_id: int) -> bool:
    """按编号删除一条长期记忆，返回是否删除成功。"""
    with _open_db() as conn:
        cursor = conn.execute("DELETE FROM memories WHERE id = ?", (memory_id,))
        return cursor.rowcount > 0


def clear_memories() -> int:
    """清空全部长期记忆，返回删除条数。"""
    with _open_db() as conn:
        cursor = conn.execute("DELETE FROM memories")
        return cursor.rowcount


def format_memories(items: list[MemoryItem]) -> str:
    """把记忆列表格式化成终端易读的档案视图。"""
    if not items:
        return "长期记忆库目前为空。你可以告诉助理你的姓名、目标岗位、技能背景或学习偏好，让它长期记住。"

    lines = [f"长期记忆档案（共 {len(items)} 条）："]
    for item in items:
        label = CATEGORY_LABELS.get(item.category, item.category)
        stars = "*" * item.importance
        tag_text = f" [{item.tags}]" if item.tags else ""
        lines.append(f"  #{item.id} [{label} | 重要度:{stars}] {item.content}{tag_text} ({item.updated_at})")
    return "\n".join(lines)
