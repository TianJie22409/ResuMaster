"""混合检索：关键词（BM25）+ 语义向量 + RRF 融合 + 重排（Rerank）。

四步流水线（每一层都在解决上一层的短板）：
1. 关键词通道（BM25）：精准命中术语、编号、专有名词，但对同义改写无能为力；
2. 语义通道（向量余弦）：能理解「换个说法」，但容易把语义相近却答非所问的片段排到前面；
3. RRF 融合：两路各出一份排序，按「名次」而不是「分数」合并 —— 两路分数量纲完全不同，
   直接相加需要归一化，而名次融合天然免归一化，是工业界最稳的默认做法；
4. 重排（Rerank）：对融合后的少量候选，用 cross-encoder 把 query 和片段拼在一起重新打分，
   精度最高但无法预计算，所以只用在最后一层。

为什么中文分词用「字符二元组」而不是 jieba？
零依赖，且对专有名词、新造词（如「Agentic RAG」）不会切错，检索召回反而更稳。
"""

import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

from resumaster.config import get_settings
from resumaster.knowledge.embeddings import embed_query, is_embedding_configured, is_rerank_configured, rerank
from resumaster.knowledge.schema import SearchHit, format_chunk_context
from resumaster.knowledge.store import StoredChunk, load_all_chunks

_BM25_K1 = 1.5
_BM25_B = 0.75
# RRF 平滑常数：越大则各路名次差异的权重越小（60 是原论文推荐的经验值）
_RRF_K = 60
# 重排相关性阈值：cross-encoder 认为低于此分的片段基本是「硬凑的邻居」，不是答案。
# 校准依据：库里确实没有答案的 query（as_tool/handoff、Redis 缓存）最高分只有 0.005~0.006，
# 而有答案的 query 普遍在 0.14~0.99，取 0.05 正好落在两者之间。
# 有了这道闸门，知识库里没有答案时才会老实说「没有」，而不是把无关内容当引用交出去。
_MIN_RERANK_SCORE = 0.05

_WORD_RE = re.compile(r"[a-z0-9_]+")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")


@dataclass(slots=True)
class SearchResult:
    """一次检索的完整结果：命中列表 + 实际生效的检索模式 + 降级说明。"""

    hits: list[SearchHit]
    mode: str
    notes: list[str] = field(default_factory=list)


def tokenize(text: str) -> list[str]:
    """英文/数字按单词切，中文按字符二元组切（零依赖分词）。"""
    lowered = text.lower()
    tokens = _WORD_RE.findall(lowered)
    for run in _CJK_RE.findall(lowered):
        if len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[index : index + 2] for index in range(len(run) - 1))
    return tokens


def bm25_scores(query_tokens: list[str], corpus_tokens: list[list[str]]) -> list[float]:
    """纯 Python BM25：按词频饱和 + 文档长度归一 + 逆文档频率打分。"""
    total_docs = len(corpus_tokens)
    if total_docs == 0:
        return []

    doc_freq: Counter[str] = Counter()
    for tokens in corpus_tokens:
        doc_freq.update(set(tokens))

    avg_len = sum(len(tokens) for tokens in corpus_tokens) / total_docs
    if avg_len == 0:
        return [0.0] * total_docs

    unique_query = list(dict.fromkeys(query_tokens))
    scores: list[float] = []

    for tokens in corpus_tokens:
        term_freq = Counter(tokens)
        doc_len = len(tokens)
        score = 0.0
        for term in unique_query:
            freq = term_freq.get(term, 0)
            if freq == 0:
                continue
            df = doc_freq[term]
            idf = math.log(1 + (total_docs - df + 0.5) / (df + 0.5))
            norm = freq + _BM25_K1 * (1 - _BM25_B + _BM25_B * doc_len / avg_len)
            score += idf * freq * (_BM25_K1 + 1) / norm
        scores.append(score)

    return scores


def _vector_norm(vector) -> float:
    return math.sqrt(math.sumprod(vector, vector))


def _top_indices(scores: list[float], limit: int) -> list[int]:
    """取分数为正的前 limit 个下标（得分为 0 说明完全没命中，不占召回名额）。"""
    ranked = sorted(
        (index for index, score in enumerate(scores) if score > 0),
        key=lambda index: scores[index],
        reverse=True,
    )
    return ranked[:limit]


def reciprocal_rank_fusion(rank_lists: list[list[int]]) -> dict[int, float]:
    """RRF：每路排序里第 r 名的贡献是 1/(k + r)，多路贡献相加。"""
    fused: dict[int, float] = defaultdict(float)
    for ranking in rank_lists:
        for rank, index in enumerate(ranking, start=1):
            fused[index] += 1.0 / (_RRF_K + rank)
    return fused


def _searchable_text(record: StoredChunk) -> str:
    """参与关键词检索的文本：文档标题 + 章节面包屑也算，否则「简历 / 字节JD」这类按文件名提问会漏召回。"""
    context = format_chunk_context(record.doc_title, record.chunk.heading)
    return f"{context}\n{record.chunk.content}" if context else record.chunk.content


def _rerank_text(record: StoredChunk) -> str:
    """送给 cross-encoder 打分的文本：必须带上「文档标题 > 完整章节面包屑」。

    实测对比过三种输入（纯正文 / 完整面包屑 / 仅末级标题），在 9 个有答案的 query 上：
    完整面包屑 top1 命中 7/9、越过相关性阈值 8/9，纯正文只有 6/9 和 6/9。
    同时补上文档标题，能让无章节标题的 TXT/PDF（例如「张三简历 > 第 1 页」）也保留语境。
    """
    context = format_chunk_context(record.doc_title, record.chunk.heading)
    return f"【{context}】\n{record.chunk.content}" if context else record.chunk.content


def _build_citation(rank: int, record: StoredChunk) -> str:
    section = f" § {record.chunk.heading}" if record.chunk.heading else ""
    return f"[{rank}] 《{record.doc_title}》{section}（来源：{record.source_path}）"


def retrieve(
    query: str,
    *,
    top_k: int = 4,
    recall_k: int = 12,
    use_rerank: bool = True,
) -> SearchResult:
    """在个人知识库里做混合检索，返回带引用溯源的命中片段。"""
    cleaned = query.strip()
    if not cleaned:
        return SearchResult(hits=[], mode="none", notes=["检索词为空"])

    records = load_all_chunks()
    if not records:
        return SearchResult(hits=[], mode="none", notes=["知识库为空，请先导入文档"])

    notes: list[str] = []
    query_tokens = tokenize(cleaned)
    corpus_tokens = [tokenize(_searchable_text(record)) for record in records]

    # ---- 通道 1：BM25 关键词召回 ----
    keyword_scores = bm25_scores(query_tokens, corpus_tokens)
    keyword_ranking = _top_indices(keyword_scores, recall_k)

    # ---- 通道 2：语义向量召回 ----
    settings = get_settings()
    vector_scores = [0.0] * len(records)
    vector_ranking: list[int] = []
    has_vectors = any(record.vector for record in records)

    if not is_embedding_configured():
        notes.append("未配置向量化服务（EMBEDDING_BASE_URL / EMBEDDING_API_KEY），本次仅使用关键词检索")
    elif not has_vectors:
        notes.append("知识库里的切块没有向量（导入时未配置向量化服务），本次仅使用关键词检索")
    else:
        stale_models = sorted(
            {record.embedding_model for record in records if record.vector}
            - {settings.embedding_model}
        )
        if stale_models:
            notes.append(
                f"部分切块的向量由旧模型 {stale_models} 生成，与当前 {settings.embedding_model} 不兼容，"
                "这些切块只参与关键词检索（重新导入即可修复）"
            )
        try:
            query_vector = embed_query(cleaned)
            query_norm = _vector_norm(query_vector)
            for index, record in enumerate(records):
                vector = record.vector
                if vector is None or record.embedding_model != settings.embedding_model:
                    continue
                if len(vector) != len(query_vector) or query_norm == 0:
                    continue
                chunk_norm = _vector_norm(vector)
                if chunk_norm == 0:
                    continue
                vector_scores[index] = math.sumprod(query_vector, vector) / (query_norm * chunk_norm)
            vector_ranking = _top_indices(vector_scores, recall_k)
        except Exception as error:  # 向量服务抖动时不能拖垮整次检索
            notes.append(f"语义向量检索失败，已降级为纯关键词检索：{error}")

    # ---- 融合：RRF 把两路名次合并成候选池 ----
    fused = reciprocal_rank_fusion([keyword_ranking, vector_ranking])
    candidates = sorted(fused, key=lambda index: fused[index], reverse=True)[:recall_k]
    if not candidates:
        return SearchResult(hits=[], mode="none", notes=["没有检索到相关片段"])

    # ---- 重排：cross-encoder 精排，不可用时退回本地启发式 ----
    # 即使只有 1 条候选也要过重排：重排不仅排序，还承担 0.05 相关性闸门职责，防止弱相关单条漏网。
    recall_mode = "hybrid" if vector_ranking else "keyword"
    rerank_scores: dict[int, float] = {}
    rerank_used = False
    if use_rerank and candidates and is_rerank_configured():
        try:
            scored = rerank(
                cleaned,
                [_rerank_text(records[index]) for index in candidates],
                top_n=len(candidates),
            )
            rerank_scores = {candidates[local_index]: score for local_index, score in scored}
            rerank_used = True
        except Exception as error:
            notes.append(f"重排服务不可用，已改用本地启发式重排：{error}")

    if rerank_used:
        # 只保留重排判定为「真正相关」的片段，宁可少给也不给硬凑的邻居
        relevant = [
            index for index in candidates if rerank_scores.get(index, 0.0) >= _MIN_RERANK_SCORE
        ]
        if not relevant:
            notes.append(
                f"召回的片段重排得分都低于 {_MIN_RERANK_SCORE}，说明知识库里没有足够相关的内容"
            )
            return SearchResult(hits=[], mode=f"{recall_mode}+rerank", notes=notes)
        ordered = sorted(relevant, key=lambda index: rerank_scores[index], reverse=True)
        final_scores = rerank_scores
    else:
        # 本地启发式：在融合分基础上，按「query 词覆盖率」放大 —— 命中词越全越靠前
        query_set = set(query_tokens)
        coverage = {
            index: len(query_set & set(corpus_tokens[index])) / len(query_set) if query_set else 0.0
            for index in candidates
        }
        final_scores = {index: fused[index] * (1.0 + 0.5 * coverage[index]) for index in candidates}
        ordered = sorted(candidates, key=lambda index: final_scores[index], reverse=True)
        notes.append("未启用 cross-encoder 重排，无法做相关性阈值过滤，结果可能包含弱相关片段")

    hits: list[SearchHit] = []
    for rank, index in enumerate(ordered[:top_k], start=1):
        record = records[index]
        hits.append(
            SearchHit(
                rank=rank,
                chunk_id=record.chunk.chunk_id,
                doc_id=record.chunk.doc_id,
                doc_title=record.doc_title,
                source_path=record.source_path,
                heading=record.chunk.heading,
                content=record.chunk.content,
                vector_score=round(vector_scores[index], 4),
                keyword_score=round(keyword_scores[index], 4),
                fused_score=round(fused[index], 4),
                rerank_score=round(final_scores.get(index, 0.0), 4),
                citation=_build_citation(rank, record),
            )
        )

    mode = f"{recall_mode}+{'rerank' if rerank_used else 'heuristic-rerank'}"
    return SearchResult(hits=hits, mode=mode, notes=notes)
