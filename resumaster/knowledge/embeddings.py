"""向量化（Embedding）与重排（Rerank）客户端。

设计取舍：
1. 全部用同步客户端（openai.OpenAI + requests）——与项目里其它工具一致，
   检索发生在工具调用内部，同步实现最简单也最容易被 /kb 指令直接复用。
2. 向量化走 OpenAI 兼容的 /embeddings 接口（硅基流动 bge-m3）；
   重排走 /rerank 接口（bge-reranker-v2-m3），它不是 OpenAI 标准接口，所以用 requests 直连。
3. 没配密钥时不做任何网络请求，由 retrieval.py 自动降级为纯关键词检索。
"""

from typing import Any

import requests
from openai import OpenAI

from resumaster.config import get_settings

# 单次请求最多送多少个切块去向量化：太大容易超单请求 token 上限，太小又浪费往返次数
_EMBED_BATCH_SIZE = 16
_EMBED_TIMEOUT_SECONDS = 30.0
_RERANK_TIMEOUT_SECONDS = 30.0


def is_embedding_configured() -> bool:
    """是否已经配好了向量化所需的地址与密钥。"""
    settings = get_settings()
    return bool(settings.embedding_base_url.strip() and settings.embedding_api_key.strip())


def is_rerank_configured() -> bool:
    """重排与向量化共用地址与密钥，且 rerank_model 非空（把 RERANK_MODEL 置空可单独关闭重排）。"""
    settings = get_settings()
    return is_embedding_configured() and bool(settings.rerank_model.strip())


def _create_client() -> OpenAI:
    settings = get_settings()
    return OpenAI(
        base_url=settings.embedding_base_url.strip(),
        api_key=settings.embedding_api_key.strip(),
        timeout=_EMBED_TIMEOUT_SECONDS,
    )


def embed_texts(texts: list[str]) -> list[list[float]]:
    """把一批文本转成向量（自动分批，返回顺序与输入严格一致）。"""
    if not texts:
        return []
    if not is_embedding_configured():
        raise RuntimeError("尚未配置 EMBEDDING_BASE_URL / EMBEDDING_API_KEY，无法向量化")

    settings = get_settings()
    vectors: list[list[float]] = []

    with _create_client() as client:
        for start in range(0, len(texts), _EMBED_BATCH_SIZE):
            batch = texts[start : start + _EMBED_BATCH_SIZE]
            response = client.embeddings.create(model=settings.embedding_model, input=batch)
            # 按返回的 index 排序，防止服务端乱序导致切块与向量错位
            ordered = sorted(response.data, key=lambda item: item.index)
            vectors.extend([list(item.embedding) for item in ordered])

    return vectors


def embed_query(query: str) -> list[float]:
    """把一条检索词转成向量。"""
    return embed_texts([query])[0]


def rerank(query: str, documents: list[str], *, top_n: int) -> list[tuple[int, float]]:
    """用 cross-encoder 重排候选片段，返回 [(原始下标, 相关度得分)]，按得分降序。

    与向量检索（双塔、提前算好向量）不同，重排模型会把 query 和每个候选拼在一起重新打分，
    精度更高但没法预先计算，所以只用来精排召回后的少量候选。
    """
    if not documents:
        return []
    if not is_rerank_configured():
        raise RuntimeError("尚未配置重排服务地址与密钥")

    settings = get_settings()
    url = settings.embedding_base_url.strip().rstrip("/") + "/rerank"
    payload: dict[str, Any] = {
        "model": settings.rerank_model,
        "query": query,
        "documents": documents,
        "top_n": min(top_n, len(documents)),
        "return_documents": False,
    }
    response = requests.post(
        url,
        headers={"Authorization": f"Bearer {settings.embedding_api_key.strip()}"},
        json=payload,
        timeout=_RERANK_TIMEOUT_SECONDS,
    )
    response.raise_for_status()
    body = response.json()

    scored = [
        (int(item["index"]), float(item["relevance_score"]))
        for item in body.get("results", [])
    ]
    scored.sort(key=lambda pair: pair[1], reverse=True)
    return scored
