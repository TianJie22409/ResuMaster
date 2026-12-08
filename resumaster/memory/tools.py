"""长期记忆工具集（MEMORY_TOOLS）。

给 Agent 提供主动“记下来 / 查档案 / 删旧记忆”的能力：
1. save_memory   ：把跨会话有价值的信息（用户画像、偏好、学习进展、薄弱点）永久存入 SQLite；
2. search_memory ：按关键词或分类从长期记忆库检索历史记录；
3. delete_memory ：删除过时或记错的长期记忆（第 6 关会给它加上人工审批刹车）。
"""

from typing import Any

from agents import function_tool

from resumaster.memory.store import (
    CATEGORY_LABELS,
    add_or_update_memory,
    query_memories,
    remove_memory,
)

_VALID_CATEGORIES = set(CATEGORY_LABELS.keys())


@function_tool(strict_mode=False)
def save_memory(
    content: str,
    category: str = "fact",
    importance: int = 3,
    tags: str = "",
) -> dict[str, Any]:
    """把对未来对话仍然有长期价值的信息存入用户的长期记忆库（跨会话永久保存）。

    只存长期有用的信息（如用户姓名、背景、目标岗位、学习偏好、技术薄弱点、长期目标），
    不要把“今天几点了”这种一次性闲聊存进来。

    Args:
        content: 简洁完整的一句事实描述，例如“用户目标投递上海的 AI Agent 实习岗位”。
        category: 分类，必须是 "profile"（个人画像）、"preference"（交流偏好）、
                  "progress"（学习/求职进展与薄弱点）或 "fact"（其他重要事实）之一。
        importance: 重要度 1~5（5 最高，如姓名/核心目标填 5，一般偏好填 3~4）。
        tags: 可选的关键词标签，用逗号分隔，例如“求职,目标城市,面试”。
    """
    if not content.strip():
        return {"error": "记忆内容不能为空"}
    safe_category = category.strip() if category.strip() in _VALID_CATEGORIES else "fact"
    item, created = add_or_update_memory(
        content,
        category=safe_category,  # type: ignore[arg-type]
        importance=importance,
        tags=tags,
    )
    return {
        "message": "已写入新长期记忆" if created else "已更新已有长期记忆",
        "memory": item.model_dump(),
    }


@function_tool(strict_mode=False)
def search_memory(query: str = "", category: str = "") -> dict[str, Any]:
    """从长期记忆库检索用户的历史画像、偏好、学习进展或重要事实。

    Args:
        query: 可选的搜索关键词（多个词用空格分隔）；留空则返回按重要度排序的核心记忆。
        category: 可选的分类筛选（"profile"、"preference"、"progress"、"fact"）；留空则查全部分类。
    """
    safe_category = category.strip() if category.strip() in _VALID_CATEGORIES else ""
    items = query_memories(query=query, category=safe_category, limit=15)
    return {
        "count": len(items),
        "memories": [item.model_dump() for item in items],
    }


@function_tool(strict_mode=False, needs_approval=True)
def delete_memory(memory_id: int) -> dict[str, Any]:
    """按编号永久删除一条过时或错误的长期记忆（高风险不可逆操作，执行前会触发人工审批）。

    Args:
        memory_id: 要删除的长期记忆整数编号。
    """
    deleted = remove_memory(memory_id)
    if not deleted:
        return {"error": f"没有找到编号为 {memory_id} 的长期记忆"}
    return {"message": f"已删除编号为 {memory_id} 的长期记忆"}


MEMORY_TOOLS = [save_memory, search_memory, delete_memory]
