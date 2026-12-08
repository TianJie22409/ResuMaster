"""RAG 知识库工具集。

分工上和第 3/5 关的工具一致：只暴露「导入 / 检索 / 查看 / 删除」四个动作，
把切块、向量化、混合检索这些细节全部藏在模块内部，Agent 只管表达意图。
"""

from typing import Any

from agents import function_tool

from resumaster.knowledge.ingest import ingest_document as _ingest
from resumaster.knowledge.retrieval import retrieve
from resumaster.knowledge.store import delete_document, list_documents


@function_tool(strict_mode=False)
def import_document(source: str, force: bool = False) -> dict[str, Any]:
    """把一份本地文档（Markdown / TXT / PDF / DOCX / CSV / TSV / XLSX）切块、向量化后导入个人知识库。

    Args:
        source: 文档来源。支持三种写法：
                1) 相对 data/ 或项目根目录的路径（如 "knowledge/简历.docx"、"data/notes/简历STAR要点.md"）；
                2) 直接写已有笔记的标题（如 "AI Agent 核心概念速记"）；
                3) data/knowledge/ 下的文件名（如 "简历.docx"、"投递记录.xlsx"）。
        force: 内容没变化时是否也强制重新切块向量化，默认 False（省 token）。
    """
    try:
        outcome = _ingest(source, force=force)
    except (ValueError, FileNotFoundError, RuntimeError, OSError) as error:
        return {"error": str(error)}

    doc = outcome.document
    return {
        "message": {
            "imported": "已首次导入知识库",
            "updated": "内容有变化，已更新知识库",
            "unchanged": "内容没变化，已跳过",
        }[outcome.status],
        "status": outcome.status,
        "vectorized": outcome.vectorized,
        "note": outcome.note,
        "document": doc.model_dump(),
    }


@function_tool(strict_mode=False)
def search_knowledge(query: str, top_k: int = 4) -> dict[str, Any]:
    """在个人知识库（简历、面经、岗位 JD、技术文档）里检索资料片段。

    采用「关键词 + 语义向量」混合检索并做重排，返回的每条片段都带引用标签。
    回答用户时必须用 [序号] 标注资料来源；知识库里没有的内容不要编造。

    Args:
        query: 要检索的问题或关键词，例如 "RAG 的重排是怎么做的"。
        top_k: 返回最相关的片段数量，默认 4。
    """
    result = retrieve(query, top_k=max(1, min(top_k, 10)))
    return {
        "mode": result.mode,
        "notes": result.notes,
        "count": len(result.hits),
        "hits": [hit.model_dump() for hit in result.hits],
        "citation_rule": "回答时在对应结论后标注 [序号]，例如「……[1]」；资料未覆盖的内容请直接说明没有依据。",
    }


@function_tool(strict_mode=False)
def list_knowledge_docs() -> dict[str, Any]:
    """查看个人知识库里已经导入了哪些文档（导入前先确认，避免重复导入）。"""
    docs = list_documents()
    return {
        "count": len(docs),
        "documents": [doc.model_dump() for doc in docs],
    }


@function_tool(strict_mode=False, needs_approval=True)
def delete_knowledge_doc(doc_id: int) -> dict[str, Any]:
    """从知识库删除一份文档及其全部切块（高风险不可逆操作，执行前会触发人工审批）。

    Args:
        doc_id: 要删除的文档整数编号（可先通过 list_knowledge_docs 查询确认）。
    """
    deleted = delete_document(doc_id)
    if not deleted:
        return {"error": f"没有找到编号为 {doc_id} 的知识库文档"}
    return {"message": f"已删除编号为 {doc_id} 的知识库文档及其全部切块"}


# 查询类工具（面试导师只查不改）
RAG_QUERY_TOOLS = [search_knowledge, list_knowledge_docs]
# 知识库管理类工具（执行专员负责落地）
RAG_MANAGE_TOOLS = [import_document, delete_knowledge_doc]
RAG_TOOLS = [*RAG_QUERY_TOOLS, *RAG_MANAGE_TOOLS]
