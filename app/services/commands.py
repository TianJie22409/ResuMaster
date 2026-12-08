"""斜杠命令清单服务：告诉前端"输入 / 之后能联想出哪些东西"。

候选分两类：
1. builtin —— 外壳自带的命令（/help、/skills、/home、/new、/dash），前端自己就能执行；
2. skill   —— 内核 skills/ 目录里的技能，选中后会变成一句"请先加载这个技能"的话发给 AI。

技能是**读**内核的 discover_skills()，不改动内核一行。
分层规矩：只写业务，不抛 HTTP 异常。
"""

from __future__ import annotations

from typing import Any

from resumaster.skills import discover_skills

# 外壳自带的命令。name 不带斜杠，前端显示时自己加。
BUILTIN_COMMANDS: list[dict[str, str]] = [
    {"name": "help", "description": "看看有哪些命令可以用", "kind": "builtin"},
    {"name": "skills", "description": "列出全部技能", "kind": "builtin"},
    {"name": "skill", "description": "点名让 AI 先加载某个技能（/skill 技能名）", "kind": "builtin"},
    {"name": "home", "description": "回到总控主管接待（取消上一轮的交接）", "kind": "builtin"},
    {"name": "new", "description": "新建一个会话", "kind": "builtin"},
    {"name": "dash", "description": "刷新右侧看板", "kind": "builtin"},
]


def skill_commands() -> list[dict[str, Any]]:
    """把内核的技能目录变成命令候选。"""
    return [
        {
            "name": meta.name,
            "description": meta.description,
            "kind": "skill",
            "triggers": list(meta.triggers),
        }
        for meta in discover_skills()
    ]


def list_commands() -> dict[str, Any]:
    """全部候选：自带命令在前，技能在后。"""
    commands = [dict(item) for item in BUILTIN_COMMANDS] + skill_commands()
    return {"count": len(commands), "commands": commands}
