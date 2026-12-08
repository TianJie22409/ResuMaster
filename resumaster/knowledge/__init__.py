"""RAG 知识库模块：文档切块、向量化入库、混合检索与引用溯源。"""

from resumaster.knowledge.embeddings import is_embedding_configured, is_rerank_configured
from resumaster.knowledge.ingest import IngestOutcome, format_knowledge_status, ingest_document
from resumaster.knowledge.retrieval import SearchResult, retrieve
from resumaster.knowledge.schema import (
    KnowledgeChunk,
    KnowledgeDocument,
    SearchHit,
    format_documents,
)
from resumaster.knowledge.store import delete_document, list_documents
from resumaster.knowledge.tools import (
    RAG_MANAGE_TOOLS,
    RAG_QUERY_TOOLS,
    RAG_TOOLS,
    delete_knowledge_doc,
    import_document,
    list_knowledge_docs,
    search_knowledge,
)

__all__ = [
    "RAG_MANAGE_TOOLS",
    "RAG_QUERY_TOOLS",
    "RAG_TOOLS",
    "IngestOutcome",
    "KnowledgeChunk",
    "KnowledgeDocument",
    "SearchHit",
    "SearchResult",
    "delete_document",
    "delete_knowledge_doc",
    "format_documents",
    "format_knowledge_status",
    "import_document",
    "ingest_document",
    "is_embedding_configured",
    "is_rerank_configured",
    "list_documents",
    "list_knowledge_docs",
    "retrieve",
    "search_knowledge",
]
