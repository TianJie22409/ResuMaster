"""动态长期记忆注入器。

核心原理（面试必考点）：
OpenAI Agents SDK 的 Agent(instructions=...) 除了传固定字符串，还可以传一个函数！
每次大模型开始思考前，SDK 会自动调用这个函数：
  -> 从 memory.sqlite 拉出用户最重要/最新的长期记忆
  -> 动态拼接到基础系统提示词后面
好处：
1. 跨会话重启后，不需要用户重新自我介绍，Agent 第一句就认识你；
2. 4 个团队成员共享同一份档案——主管刚记住的新信息，下一秒面试导师立刻就能看到！
"""

from collections.abc import Callable
from typing import Any

from agents import Agent, RunContextWrapper

from resumaster.memory.store import CATEGORY_LABELS, query_memories

# 运行时开关：关掉后 instructions 只返回基础提示词，不再拼接长期记忆档案。
# SDK 每次调用模型前都会重新执行 instructions 函数，所以这里改完下一轮对话立即生效。
_INJECTION_ENABLED = True


def set_memory_injection(enabled: bool) -> None:
    """开启/关闭长期记忆自动注入（仅影响本进程，重启后恢复默认开启）。"""
    global _INJECTION_ENABLED
    _INJECTION_ENABLED = enabled


def is_memory_injection_enabled() -> bool:
    """当前是否处于自动注入开启状态。"""
    return _INJECTION_ENABLED


def with_long_term_memory(
    base_instructions: str,
    *,
    max_items: int = 15,
) -> Callable[[RunContextWrapper[Any], Agent[Any]], str]:
    """把静态岗位说明书包装成“每次自动注入最新长期记忆”的动态提示词函数。"""

    def _build_instructions(_ctx: RunContextWrapper[Any], _agent: Agent[Any]) -> str:
        if not _INJECTION_ENABLED:
            return base_instructions

        items = query_memories(limit=max_items)
        if not items:
            return base_instructions

        lines = [
            "【用户的长期记忆档案（跨会话自动加载，请自然运用，无需逐条背诵）】",
        ]
        for item in items:
            label = CATEGORY_LABELS.get(item.category, item.category)
            lines.append(f"- [#{item.id} {label}] {item.content}")
        memory_block = "\n".join(lines)
        return f"{base_instructions}\n\n{memory_block}"

    return _build_instructions
