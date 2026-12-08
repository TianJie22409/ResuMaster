"""技能目录动态注入中间件（可与长期记忆中间件自由组合）。

用法示例：
    instructions=with_skills_directory(with_long_term_memory(BASE_INSTRUCTIONS))

每次调用模型前实时扫描 skills/ 目录拼出极简目录，新增 SKILL.md 无需重启也能被发现。
"""

from collections.abc import Callable
from typing import Any

from agents import Agent, RunContextWrapper

from resumaster.skills.loader import build_skills_directory_prompt, discover_skills

InstructionsProvider = Callable[[RunContextWrapper[Any], Agent[Any]], str]


def with_skills_directory(
    base_instructions: str | InstructionsProvider,
) -> InstructionsProvider:
    """把静态提示词或动态提示词函数包装成“自动附带极简技能目录”的动态提示词函数。"""

    def _build_instructions(ctx: RunContextWrapper[Any], agent: Agent[Any]) -> str:
        resolved = (
            base_instructions(ctx, agent)
            if callable(base_instructions)
            else base_instructions
        )
        directory = build_skills_directory_prompt(discover_skills())
        if not directory:
            return resolved
        return f"{resolved}\n\n{directory}"

    return _build_instructions
