"""技能模块按需加载工具集。"""

from typing import Any

from agents import function_tool

from resumaster.skills.loader import discover_skills, get_skill


@function_tool(strict_mode=False)
def list_skills() -> dict[str, Any]:
    """查看当前所有可用的专业技能模块清单（仅返回名称、简介和适用场景）。"""
    skills = discover_skills()
    return {
        "count": len(skills),
        "skills": [
            {
                "name": meta.name,
                "description": meta.description,
                "triggers": list(meta.triggers),
                "body_chars": meta.body_chars,
            }
            for meta in skills
        ],
    }


@function_tool(strict_mode=False)
def load_skill(skill_name: str) -> dict[str, Any]:
    """按需加载指定技能模块的完整 SOP 说明书（Progressive Disclosure 第二层）。

    当用户任务命中某个技能（如 resume-star / jd-analysis / mock-interview-rubric）时，
    先调用本工具获取完整步骤、格式模板与红线要求，再严格按规范完成任务。

    Args:
        skill_name: 技能名称，例如 "resume-star"、"jd-analysis"、"mock-interview-rubric"。
    """
    doc = get_skill(skill_name)
    if doc is None:
        available = [meta.name for meta in discover_skills()]
        return {
            "error": f"未找到名为 '{skill_name}' 的技能模块。",
            "available_skills": available,
        }

    return {
        "name": doc.meta.name,
        "description": doc.meta.description,
        "triggers": list(doc.meta.triggers),
        "instructions": doc.body,
        "execution_rule": "请严格遵循以上技能规范（instructions）的步骤、格式与红线完成用户任务。",
    }


SKILL_TOOLS = [list_skills, load_skill]
