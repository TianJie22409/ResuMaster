"""知识库路由：网页上传文档并导入知识库。

三道安全门：
1. 只收内核支持的扩展名（.md / .txt / .pdf / .docx / .csv / .tsv / .xlsx 等）；
2. 文件名清洗，绝不允许写到 data/knowledge/ 以外（防"路径穿越"）；
3. 大小上限 20 MB，并且是"边读边算"，超大文件不会把内存占满。
"""

from __future__ import annotations

import re
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from app.db.models import User
from app.routers.auth import current_user
from resumaster.knowledge import ingest_document
from resumaster.knowledge.chunking import SUPPORTED_SUFFIXES, knowledge_dir

router = APIRouter(prefix="/api/knowledge", tags=["知识库"])

# 上传大小上限：20 MB
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
# 每次从网络读 1 MB，攒够就检查大小
_CHUNK_SIZE = 1024 * 1024


def _safe_filename(name: str | None) -> str:
    """清洗上传文件名：只留文件名本身，去掉目录和危险字符。

    比如 "../../evil.md" 会被洗成 "evil.md"，不可能跑到 data/knowledge/ 外面去。
    """
    raw = (name or "").replace("\\", "/").split("/")[-1]  # 去掉目录部分
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", raw).strip(". ")
    return cleaned or "未命名文件"


@router.post("/upload", summary="上传文档并导入知识库")
async def upload(file: UploadFile = File(...), user: User = Depends(current_user)):
    filename = _safe_filename(file.filename)
    suffix = Path(filename).suffix.lower()

    # 第 1 道门：格式
    if suffix not in SUPPORTED_SUFFIXES:
        supported = "、".join(sorted(SUPPORTED_SUFFIXES))
        raise HTTPException(
            status_code=400,
            detail=f"不支持的文件类型 {suffix or '（没有扩展名）'}；目前支持：{supported}",
        )

    # 第 3 道门：大小。边读边累加，超了就立刻停，不会把大文件整个读进内存
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail="文件太大，上限 20 MB")
        chunks.append(chunk)
    content = b"".join(chunks)

    if not content:
        raise HTTPException(status_code=400, detail="文件是空的")

    # 第 2 道门：路径。knowledge_dir() 就是 data/knowledge/，内核的沙盒根目录
    target = knowledge_dir() / filename
    target.write_bytes(content)  # 同名直接覆盖（内核会按内容哈希判断是"更新"还是"没变化"）

    try:
        outcome = ingest_document(str(target))
    except ValueError as exc:
        target.unlink(missing_ok=True)  # 入库失败就别留下一个没用的文件
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    document = outcome.document
    return {
        "ok": True,
        "status": outcome.status,  # imported 首次 / updated 内容变了 / unchanged 内容没变
        "vectorized": outcome.vectorized,
        "note": outcome.note,
        "document": {
            "doc_id": document.doc_id,
            "title": document.title,
            "source_path": document.source_path,
            "chunk_count": document.chunk_count,
            "char_count": document.char_count,
        },
    }
