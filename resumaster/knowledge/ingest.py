"""导入流水线：加载 -> 切块 -> 向量化 -> 落库。

单独拆一层的原因：Agent 的 import_document 工具和终端 /kb import 指令共用同一条流水线，
保证「模型导入」和「手动导入」的结果完全一致，不会出现两套逻辑各自跑偏。
"""

from dataclasses import dataclass

from resumaster.config import get_settings
from resumaster.knowledge.chunking import (
    load_document_text,
    relative_source_path,
    resolve_source_path,
    split_document,
)
from resumaster.knowledge.embeddings import (
    embed_texts,
    is_embedding_configured,
    is_rerank_configured,
)
from resumaster.knowledge.schema import KnowledgeDocument, format_chunk_context, format_documents
from resumaster.knowledge.store import (
    compute_text_hash,
    document_has_vectors,
    find_document_by_path,
    list_documents,
    save_document,
)


@dataclass(slots=True)
class IngestOutcome:
    """一次导入的结果：文档 + 状态 + 是否真的向量化了 + 提示信息。"""

    document: KnowledgeDocument
    status: str  # imported（首次）/ updated（内容变了）/ unchanged（内容没变，跳过）
    vectorized: bool
    note: str = ""


def _embeddable_text(doc_title: str, heading: str, content: str) -> str:
    """送去向量化的文本：把文档标题和章节面包屑一起带上，让无标题 TXT/PDF 也能按文件名语义命中。"""
    prefix = format_chunk_context(doc_title, heading)
    return f"{prefix}\n{content}" if prefix else content


def ingest_document(source: str, *, force: bool = False) -> IngestOutcome:
    """把一份文档导入知识库（内容与向量均已是最新且未强制时直接跳过，避免重复烧 embedding 的钱）。"""
    path = resolve_source_path(source)
    rel_path = relative_source_path(path)
    text = load_document_text(path)
    file_hash = compute_text_hash(text)
    settings = get_settings()
    embedding_ready = is_embedding_configured()

    existing = find_document_by_path(rel_path)
    if existing is not None and existing.file_hash == file_hash and not force:
        has_current_vectors = document_has_vectors(
            existing.doc_id,
            embedding_model=settings.embedding_model if embedding_ready else None,
        )
        # 仅当「没配向量服务」或「已有向量且与当前模型版本一致」时跳过；
        # 若之前是纯关键词入库/旧向量模型，现在配好了新服务，则自动补算升级，不用手动 force。
        if not embedding_ready or has_current_vectors:
            return IngestOutcome(
                document=existing,
                status="unchanged",
                vectorized=has_current_vectors,
                note="内容与上次导入完全一致，已跳过（需要重算可传 force=True 或运行 /kb import --force）"
                if has_current_vectors
                else "内容没变，但这份文档当初是按纯关键词入库的；配好 EMBEDDING_API_KEY 后重新导入会自动补上向量",
            )

    drafts = split_document(text)
    if not drafts:
        raise ValueError(f"{rel_path} 里没有切出任何有效内容")

    doc_title = path.stem
    note = ""
    vectors: list[list[float]] | None = None
    vectorized = False
    if embedding_ready:
        try:
            vectors = embed_texts(
                [_embeddable_text(doc_title, heading, content) for heading, content in drafts]
            )
            vectorized = True
        except Exception as error:  # 向量化失败也要能入库，至少关键词检索可用
            note = f"向量化失败，已按纯关键词方式入库：{error}"
    else:
        note = "未配置向量化服务，已按纯关键词方式入库（配好 EMBEDDING_API_KEY 后重新导入即可自动补上向量）"

    document = save_document(
        title=doc_title,
        source_path=rel_path,
        file_hash=file_hash,
        chunks=drafts,
        vectors=vectors,
        embedding_model=settings.embedding_model if vectorized else "",
    )
    return IngestOutcome(
        document=document,
        status="updated" if existing is not None else "imported",
        vectorized=vectorized,
        note=note,
    )


def format_knowledge_status() -> str:
    """渲染 /kb 终端面板：文档清单 + 向量化能力状态 + 导入目录提示。"""
    lines = [format_documents(list_documents())]
    settings = get_settings()
    if is_embedding_configured():
        rerank_label = settings.rerank_model if is_rerank_configured() else "已关闭（本地启发式重排）"
        lines.append(f"  向量模型：{settings.embedding_model} | 重排模型：{rerank_label}")
    else:
        lines.append("  向量模型：未配置（检索自动降级为纯关键词 + 本地启发式重排）")
    lines.append("  导入目录：data/knowledge/（支持子目录，也会扫描 data/notes/ 里的已有笔记）")
    return "\n".join(lines)
