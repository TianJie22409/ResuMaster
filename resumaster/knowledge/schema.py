"""RAG 知识库的结构化数据模型。

三类模型对应 RAG 生命周期的三个阶段：
1. KnowledgeDocument —— 一份导入的原始文档（简历 / 面经 / JD / 技术文档）；
2. KnowledgeChunk    —— 文档切块后的最小检索单元（带章节标题，方便溯源）；
3. SearchHit         —— 一次混合检索的命中结果，附带各路得分与引用标签。
"""

from pydantic import BaseModel, Field


class KnowledgeDocument(BaseModel):
    """知识库里的一份文档。"""

    doc_id: int
    title: str
    source_path: str = Field(description="文档来源路径（相对项目根目录），用于引用溯源")
    file_hash: str = Field(description="原文内容哈希，用于判断是否需要重新切块向量化")
    chunk_count: int = Field(default=0)
    char_count: int = Field(default=0)
    created_at: str
    updated_at: str


class KnowledgeChunk(BaseModel):
    """文档切块后的单个检索单元。"""

    chunk_id: int
    doc_id: int
    chunk_index: int = Field(description="在该文档内的顺序编号，从 0 开始")
    heading: str = Field(default="", description="所属章节标题（面包屑），提升可解释性")
    content: str
    char_count: int = Field(default=0)


class SearchHit(BaseModel):
    """一条检索命中结果：内容 + 多路得分 + 引用溯源标签。"""

    rank: int
    chunk_id: int
    doc_id: int
    doc_title: str
    source_path: str
    heading: str
    content: str
    vector_score: float = Field(default=0.0, description="语义向量余弦相似度")
    keyword_score: float = Field(default=0.0, description="BM25 关键词得分")
    fused_score: float = Field(default=0.0, description="RRF 融合得分")
    rerank_score: float = Field(default=0.0, description="重排得分（越大越相关）")
    citation: str = Field(description="引用标签，如 [1] 《简历》 § 项目经历")


def format_chunk_context(doc_title: str, heading: str) -> str:
    """拼出「文档标题 > 章节面包屑」上下文前缀（自动去重）。

    向量化、BM25 关键词检索和 cross-encoder 重排共用这一前缀，
    确保 PDF（只有「第 1 页」标题）或无标题 TXT（如「字节JD.txt」）也能按文件名准确召回。
    """
    clean_title = doc_title.strip()
    clean_heading = heading.strip()
    if clean_title and clean_heading:
        if clean_title.lower() in clean_heading.lower():
            return clean_heading
        return f"{clean_title} > {clean_heading}"
    return clean_heading or clean_title


def format_documents(docs: list[KnowledgeDocument]) -> str:
    """把文档清单渲染成终端易读的知识库面板。"""
    if not docs:
        return "知识库目前为空。可以把简历/面经/JD 放进 data/knowledge/ 后输入 /kb import 导入。"

    total_chunks = sum(doc.chunk_count for doc in docs)
    lines = [f"个人知识库（共 {len(docs)} 份文档 / {total_chunks} 个切块）："]
    for doc in docs:
        lines.append(
            f"  #{doc.doc_id} {doc.title}（{doc.chunk_count} 块 | {doc.char_count} 字 | {doc.source_path}）"
        )
    return "\n".join(lines)
