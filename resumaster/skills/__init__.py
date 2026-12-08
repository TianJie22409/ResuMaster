"""第 11 关：技能模块按需加载（Skills / Progressive Disclosure）。"""

from resumaster.skills.context import with_skills_directory
from resumaster.skills.loader import (
    SkillDocument,
    SkillMeta,
    build_skills_directory_prompt,
    discover_skills,
    format_skills_catalog,
    get_skill,
    skills_dir,
)
from resumaster.skills.tools import SKILL_TOOLS, list_skills, load_skill

__all__ = [
    "SKILL_TOOLS",
    "SkillDocument",
    "SkillMeta",
    "build_skills_directory_prompt",
    "discover_skills",
    "format_skills_catalog",
    "get_skill",
    "list_skills",
    "load_skill",
    "skills_dir",
    "with_skills_directory",
]
