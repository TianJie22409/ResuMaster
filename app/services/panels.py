"""看板服务：把内核已经存在的数据直接读出来（零 token）。

为什么是零 token：
待办、笔记、计划、长期记忆、知识库、技能都躺在本地文件 / SQLite 里，
直接读就行，**不用问大模型**。所以看板不花钱、秒回，
而且和命令行 /team /plan /memory /kb 看到的内容完全一致（读的是同一份数据）。

注意：这些数据目前是**单用户**的（都读 get_settings().data_dir），
所以所有账号看到的都是同一份。多用户隔离按计划留到后面做。

分层规矩：只写业务，不抛 HTTP 异常。
"""

from __future__ import annotations

from typing import Any

from agents import Agent
from agents.mcp import MCPServerManager

from resumaster.knowledge import is_embedding_configured, is_rerank_configured, list_documents
from resumaster.knowledge.store import load_all_chunks
from resumaster.mcp_client import format_mcp_status
from resumaster.memory import is_memory_injection_enabled, query_memories
from resumaster.planning import get_latest_plan
from resumaster.skills import discover_skills, get_skill
from resumaster.tools.notes import list_notes, read_note
from resumaster.tools.todos import list_todos


def team_panel(team: dict[str, Agent]) -> dict[str, Any]:
    """团队：每个成员的名字、本地工具、外部 MCP、可交接给谁。"""
    members = []
    for key, agent in team.items():
        members.append(
            {
                "key": key,
                "name": agent.name,
                "tools": [tool.name for tool in agent.tools],
                "mcp_servers": [server.name for server in getattr(agent, "mcp_servers", [])],
                "handoffs": [
                    getattr(h, "agent_name", getattr(h, "name", str(h))) for h in agent.handoffs
                ],
            }
        )
    return {"count": len(members), "members": members}


def plan_panel() -> dict[str, Any]:
    """当前任务计划；还没有计划时 plan 为 null。"""
    plan = get_latest_plan()
    if plan is None:
        return {"plan": None}
    return {
        "plan": {
            "plan_id": plan.plan_id,
            "goal": plan.goal,
            "created_at": plan.created_at,
            "progress": plan.progress_summary(),
            "steps": [
                {
                    "step_id": step.step_id,
                    "title": step.title,
                    "status": step.status,
                    "result_note": step.result_note,
                }
                for step in plan.steps
            ],
        }
    }


def todos_panel() -> dict[str, Any]:
    """待办清单。

    list_todos 被 @function_tool 包成了"帽子"，不能直接调用；
    用 __wrapped__ 取出帽子下面的原函数直接调，才是零 token。
    """
    data = list_todos.__wrapped__(status="all")
    return {"count": data["count"], "todos": data["todos"]}


def notes_panel() -> dict[str, Any]:
    """笔记清单（只列标题和修改时间，不读正文，省内存）。"""
    data = list_notes.__wrapped__()
    return {"count": data["count"], "notes": data["notes"]}


def memories_panel(limit: int = 50) -> dict[str, Any]:
    """长期记忆档案 + "是否自动注入提示词"开关状态。"""
    items = query_memories(limit=limit)
    return {
        "count": len(items),
        "injection_enabled": is_memory_injection_enabled(),
        "items": [
            {
                "id": item.id,
                "category": item.category,
                "content": item.content,
                "tags": item.tags,
                "importance": item.importance,
                "created_at": item.created_at,
                "updated_at": item.updated_at,
            }
            for item in items
        ],
    }


def knowledge_panel() -> dict[str, Any]:
    """知识库文档清单 + 向量 / 重排是否已配置。"""
    documents = list_documents()
    return {
        "count": len(documents),
        "total_chunks": sum(doc.chunk_count for doc in documents),
        "embedding_configured": is_embedding_configured(),
        "rerank_configured": is_rerank_configured(),
        "documents": [
            {
                "doc_id": doc.doc_id,
                "title": doc.title,
                "source_path": doc.source_path,
                "chunk_count": doc.chunk_count,
                "char_count": doc.char_count,
                "created_at": doc.created_at,
                "updated_at": doc.updated_at,
            }
            for doc in documents
        ],
    }


def skills_panel() -> dict[str, Any]:
    """技能目录（只列元信息，不读正文）。"""
    metas = discover_skills()
    return {
        "count": len(metas),
        "skills": [
            {
                "name": meta.name,
                "description": meta.description,
                "triggers": list(meta.triggers),
                "folder_name": meta.folder_name,
                "body_chars": meta.body_chars,
            }
            for meta in metas
        ],
    }


async def mcp_panel(
    mcp_manager: MCPServerManager | None, skipped_notices: list[str] | None
) -> dict[str, Any]:
    """外部 MCP 状态：连上的、失败的、被跳过的，外加内核原版的状态文字。"""
    active: list[str] = []
    failed: list[dict[str, str]] = []
    text = ""

    if mcp_manager is not None:
        active = [server.name for server in mcp_manager.active_servers]
        failed = [
            {"name": server.name, "error": str(mcp_manager.errors.get(server))}
            for server in mcp_manager.failed_servers
        ]
        # 内核已经写好了漂亮的终端版状态说明，直接拿来用
        text = await format_mcp_status(mcp_manager, skipped_notices or [])

    return {
        "active": active,
        "failed": failed,
        "skipped": list(skipped_notices or []),
        "text": text,
    }


# ================= 详情（看板里点进去看） =================
def note_detail(title: str) -> dict[str, Any] | None:
    """笔记全文；不存在返回 None（由路由翻译成 404）。"""
    data = read_note.__wrapped__(title=title)
    if "error" in data:
        return None
    return {"title": data["title"], "content": data["content"]}


def skill_detail(name: str) -> dict[str, Any] | None:
    """技能详情：元信息 + 完整 SOP 正文；不存在返回 None。"""
    document = get_skill(name)
    if document is None:
        return None
    meta = document.meta
    return {
        "name": meta.name,
        "description": meta.description,
        "triggers": list(meta.triggers),
        "folder_name": meta.folder_name,
        "source_path": str(meta.source_path),
        "body_chars": meta.body_chars,
        "body": document.body,
    }


def knowledge_detail(doc_id: int) -> dict[str, Any] | None:
    """知识库某篇文档的详情：元信息 + 全部切块（章节面包屑 + 正文）；不存在返回 None。"""
    document = next((doc for doc in list_documents() if doc.doc_id == doc_id), None)
    if document is None:
        return None

    # load_all_chunks() 会把库里所有切块都读出来（个人知识库规模不大，够用）
    chunks = [item for item in load_all_chunks() if item.chunk.doc_id == doc_id]
    chunks.sort(key=lambda item: item.chunk.chunk_index)

    return {
        "document": {
            "doc_id": document.doc_id,
            "title": document.title,
            "source_path": document.source_path,
            "chunk_count": document.chunk_count,
            "char_count": document.char_count,
            "created_at": document.created_at,
            "updated_at": document.updated_at,
        },
        "vectorized_chunks": sum(1 for item in chunks if item.vector is not None),
        "chunks": [
            {
                "chunk_index": item.chunk.chunk_index,
                "heading": item.chunk.heading,
                "char_count": item.chunk.char_count,
                "has_vector": item.vector is not None,
                "content": item.chunk.content,
            }
            for item in chunks
        ],
    }
