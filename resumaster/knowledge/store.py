"""知识库存储层：SQLite 存文档与切块，向量以 BLOB 形式存在同一张表里。

为什么不用 Chroma / FAISS / Milvus 这类专门向量库？
1. 个人知识库规模很小（几十份文档、几千个切块），纯 Python 余弦相似度已经够快；
2. 零额外依赖，延续项目「sqlite3 + 标准库」的极简风格，装不上包也能跑；
3. 文档元数据、切块正文、向量放在同一个事务里，入库/删除天然原子，不会出现「正文在、向量丢了」。

向量用 array('f')（float32）序列化成 BLOB：1024 维只占 4KB，比存 JSON 文本小十倍以上，
而且省掉了每次检索时的 JSON 解析开销。
"""

import hashlib
import sqlite3
import threading
from array import array
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from resumaster.config import get_settings
from resumaster.knowledge.schema import KnowledgeChunk, KnowledgeDocument

# 线程锁：模型并行调用检索/导入工具时，保证「读-改-写」排队执行
_KB_LOCK = threading.Lock()


@dataclass(slots=True)
class StoredChunk:
    """检索时用到的切块完整记录：正文 + 所属文档信息 + 向量。"""

    chunk: KnowledgeChunk
    doc_title: str
    source_path: str
    vector: array | None
    embedding_model: str


def _db_path() -> Path:
    data_dir = get_settings().data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "knowledge.sqlite"


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(_db_path(), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS kb_documents (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            source_path TEXT NOT NULL UNIQUE,
            file_hash TEXT NOT NULL,
            chunk_count INTEGER NOT NULL DEFAULT 0,
            char_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS kb_chunks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id INTEGER NOT NULL,
            chunk_index INTEGER NOT NULL,
            heading TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL,
            char_count INTEGER NOT NULL DEFAULT 0,
            embedding BLOB,
            embedding_model TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_kb_chunks_doc ON kb_chunks(doc_id);
        """
    )
    return conn


@contextmanager
def _open_db() -> Iterator[sqlite3.Connection]:
    """统一管理线程锁、事务提交/回滚与连接关闭，防止 Windows 下遗留 SQLite 文件句柄。"""
    with _KB_LOCK:
        conn = _connect()
        try:
            with conn:
                yield conn
        finally:
            conn.close()


def compute_text_hash(text: str) -> str:
    """对提取出的正文算哈希，用来判断文档是否变过（变过才需要重新向量化，省钱）。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _vector_to_blob(vector: list[float]) -> bytes:
    return array("f", vector).tobytes()


def _blob_to_vector(blob: bytes) -> array:
    restored = array("f")
    restored.frombytes(blob)
    return restored


def _row_to_document(row: sqlite3.Row) -> KnowledgeDocument:
    return KnowledgeDocument(
        doc_id=row["id"],
        title=row["title"],
        source_path=row["source_path"],
        file_hash=row["file_hash"],
        chunk_count=row["chunk_count"],
        char_count=row["char_count"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def find_document_by_path(source_path: str) -> KnowledgeDocument | None:
    """按来源路径查文档（用于判断是否已导入、内容是否变化）。"""
    with _open_db() as conn:
        row = conn.execute(
            "SELECT * FROM kb_documents WHERE source_path = ? LIMIT 1",
            (source_path,),
        ).fetchone()
    return _row_to_document(row) if row is not None else None


def save_document(
    *,
    title: str,
    source_path: str,
    file_hash: str,
    chunks: list[tuple[str, str]],
    vectors: list[list[float]] | None,
    embedding_model: str,
) -> KnowledgeDocument:
    """整体替换式入库：同路径已有文档时，先删旧切块再写新切块（同一事务内完成）。

    chunks 是 [(面包屑标题, 正文)]；vectors 与 chunks 一一对应，没有向量化时传 None。
    """
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    char_count = sum(len(content) for _, content in chunks)

    with _open_db() as conn:
        existing = conn.execute(
            "SELECT id FROM kb_documents WHERE source_path = ? LIMIT 1",
            (source_path,),
        ).fetchone()

        if existing is not None:
            doc_id = existing["id"]
            conn.execute("DELETE FROM kb_chunks WHERE doc_id = ?", (doc_id,))
            conn.execute(
                """
                UPDATE kb_documents
                SET title = ?, file_hash = ?, chunk_count = ?, char_count = ?, updated_at = ?
                WHERE id = ?
                """,
                (title, file_hash, len(chunks), char_count, now, doc_id),
            )
        else:
            cursor = conn.execute(
                """
                INSERT INTO kb_documents
                    (title, source_path, file_hash, chunk_count, char_count, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (title, source_path, file_hash, len(chunks), char_count, now, now),
            )
            doc_id = int(cursor.lastrowid)

        conn.executemany(
            """
            INSERT INTO kb_chunks
                (doc_id, chunk_index, heading, content, char_count, embedding, embedding_model)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    doc_id,
                    index,
                    heading,
                    content,
                    len(content),
                    _vector_to_blob(vectors[index]) if vectors is not None else None,
                    embedding_model if vectors is not None else "",
                )
                for index, (heading, content) in enumerate(chunks)
            ],
        )

        row = conn.execute("SELECT * FROM kb_documents WHERE id = ?", (doc_id,)).fetchone()

    return _row_to_document(row)


def delete_document(doc_id: int) -> bool:
    """删除一份文档及其全部切块，返回是否真的删掉了。"""
    with _open_db() as conn:
        cursor = conn.execute("DELETE FROM kb_documents WHERE id = ?", (doc_id,))
        if cursor.rowcount == 0:
            return False
        conn.execute("DELETE FROM kb_chunks WHERE doc_id = ?", (doc_id,))
    return True


def list_documents() -> list[KnowledgeDocument]:
    """按导入时间倒序列出知识库里的全部文档。"""
    with _open_db() as conn:
        rows = conn.execute("SELECT * FROM kb_documents ORDER BY id DESC").fetchall()
    return [_row_to_document(row) for row in rows]


def document_has_vectors(doc_id: int, *, embedding_model: str | None = None) -> bool:
    """这份文档的全部切块是否都已带向量；指定 embedding_model 时还会校验模型版本一致。"""
    with _open_db() as conn:
        if embedding_model is None:
            row = conn.execute(
                """
                SELECT COUNT(1) AS total,
                       SUM(CASE WHEN embedding IS NOT NULL THEN 1 ELSE 0 END) AS vectored
                FROM kb_chunks WHERE doc_id = ?
                """,
                (doc_id,),
            ).fetchone()
        else:
            row = conn.execute(
                """
                SELECT COUNT(1) AS total,
                       SUM(
                           CASE WHEN embedding IS NOT NULL AND embedding_model = ? THEN 1 ELSE 0 END
                       ) AS vectored
                FROM kb_chunks WHERE doc_id = ?
                """,
                (embedding_model, doc_id),
            ).fetchone()
    total = row["total"] or 0
    vectored = row["vectored"] or 0
    return total > 0 and vectored == total


def load_all_chunks() -> list[StoredChunk]:
    """把全部切块连同向量一次性载入内存（个人知识库规模小，直接全量比对即可）。"""
    with _open_db() as conn:
        rows = conn.execute(
            """
            SELECT c.id, c.doc_id, c.chunk_index, c.heading, c.content, c.char_count,
                   c.embedding, c.embedding_model, d.title, d.source_path
            FROM kb_chunks AS c
            JOIN kb_documents AS d ON d.id = c.doc_id
            ORDER BY c.doc_id, c.chunk_index
            """
        ).fetchall()

    records: list[StoredChunk] = []
    for row in rows:
        blob = row["embedding"]
        records.append(
            StoredChunk(
                chunk=KnowledgeChunk(
                    chunk_id=row["id"],
                    doc_id=row["doc_id"],
                    chunk_index=row["chunk_index"],
                    heading=row["heading"],
                    content=row["content"],
                    char_count=row["char_count"],
                ),
                doc_title=row["title"],
                source_path=row["source_path"],
                vector=_blob_to_vector(blob) if blob else None,
                embedding_model=row["embedding_model"],
            )
        )
    return records
