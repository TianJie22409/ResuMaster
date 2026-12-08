"""技能模块加载器（Skills / Progressive Disclosure 渐进式披露）。

设计理念：
1. 文件驱动、热插拔：每个技能是一个独立目录 `skills/<skill-name>/SKILL.md`，
   顶部用 `---` 写明 name / description / triggers，下面写完整 SOP 说明书；
   以后你想加新技能，直接丢一个文件夹进去就能被自动发现，不用改一行 Python 代码。
2. 两层渐进式披露（省 Token + 防指令冲突）：
   - 第一层（常驻极简目录）：只把每个技能的「名称 + 一句话简介 + 触发词」注入系统提示词，
     整个目录通常只有一百来字，不挤占上下文；
   - 第二层（按需完整加载）：只有当用户任务命中某个技能时，智能体才调用 `load_skill(skill_name)`
     读取该技能的完整 Markdown SOP 并严格执行。
3. 安全查找：`get_skill` 只从 `skills/` 下自动发现的清单里匹配，天然杜绝路径穿越。
"""

import re
from dataclasses import dataclass
from pathlib import Path

from resumaster.config import get_settings

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n?(.*)$", re.DOTALL)


@dataclass(slots=True)
class SkillMeta:
    """技能的第一层元信息（极简，常驻提示词目录）。"""

    name: str
    description: str
    triggers: tuple[str, ...]
    folder_name: str
    source_path: Path
    body_chars: int


@dataclass(slots=True)
class SkillDocument:
    """技能的完整内容（第二层，调用 load_skill 时按需读取）。"""

    meta: SkillMeta
    body: str


def skills_dir() -> Path:
    """返回技能模块根目录（默认 ResuMaster/skills/）。"""
    return get_settings().skills_dir.resolve()


def _parse_frontmatter(raw_text: str) -> tuple[dict[str, str | list[str]], str]:
    """零依赖解析 SKILL.md 顶部的简单 YAML frontmatter（支持 key: value 与简单短横线列表）。"""
    normalized = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    match = _FRONTMATTER_RE.match(normalized)
    if match is None:
        return {}, normalized.strip()

    header_block, body = match.group(1), match.group(2).strip()
    fields: dict[str, str | list[str]] = {}
    current_list_key: str | None = None

    for line in header_block.split("\n"):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("- ") and current_list_key is not None:
            item = stripped[2:].strip().strip('"').strip("'")
            existing = fields.setdefault(current_list_key, [])
            if isinstance(existing, list) and item:
                existing.append(item)
            continue

        if ":" in line:
            key, _, value = line.partition(":")
            clean_key = key.strip().lower()
            clean_val = value.strip().strip('"').strip("'")
            if clean_val:
                fields[clean_key] = clean_val
                current_list_key = None
            else:
                fields[clean_key] = []
                current_list_key = clean_key

    return fields, body


def _parse_triggers(raw_triggers: str | list[str] | None) -> tuple[str, ...]:
    if not raw_triggers:
        return ()
    if isinstance(raw_triggers, list):
        return tuple(item.strip() for item in raw_triggers if item.strip())
    # 支持中文逗号、英文逗号、顿号、竖线分隔
    parts = re.split(r"[,，、|]+", raw_triggers)
    return tuple(item.strip() for item in parts if item.strip())


def parse_skill_file(path: Path) -> SkillDocument:
    """解析单个 SKILL.md 文件为 SkillDocument。"""
    raw_text = path.read_text(encoding="utf-8", errors="replace")
    fields, body = _parse_frontmatter(raw_text)

    folder_name = path.parent.name
    raw_name = fields.get("name", folder_name)
    name = raw_name if isinstance(raw_name, str) and raw_name.strip() else folder_name

    raw_desc = fields.get("description", "")
    description = (
        raw_desc.strip()
        if isinstance(raw_desc, str) and raw_desc.strip()
        else f"技能模块 {name}"
    )
    triggers = _parse_triggers(fields.get("triggers"))

    meta = SkillMeta(
        name=name,
        description=description,
        triggers=triggers,
        folder_name=folder_name,
        source_path=path.resolve(),
        body_chars=len(body),
    )
    return SkillDocument(meta=meta, body=body)


def discover_skills() -> list[SkillMeta]:
    """扫描 skills/*/SKILL.md，返回按名称排序的可用技能元信息列表。"""
    root = skills_dir()
    if not root.exists() or not root.is_dir():
        return []

    discovered: list[SkillMeta] = []
    for child in sorted(root.iterdir()):
        if not child.is_dir():
            continue
        skill_file = child / "SKILL.md"
        if not skill_file.is_file():
            continue
        try:
            doc = parse_skill_file(skill_file)
            if doc.body:
                discovered.append(doc.meta)
        except OSError:
            continue

    discovered.sort(key=lambda meta: meta.name.lower())
    return discovered


def get_skill(skill_name: str) -> SkillDocument | None:
    """按技能名称（或目录名，大小写不敏感）加载完整 SkillDocument；不存在时返回 None。"""
    target = skill_name.strip().lower()
    if not target:
        return None

    for meta in discover_skills():
        if meta.name.lower() == target or meta.folder_name.lower() == target:
            try:
                return parse_skill_file(meta.source_path)
            except OSError:
                return None
    return None


def build_skills_directory_prompt(skills: list[SkillMeta]) -> str:
    """把技能元信息压缩成极简第一层目录，注入 Agent 系统提示词（省 Token）。"""
    if not skills:
        return ""

    lines = [
        "【可用专业技能模块（按需加载 / Progressive Disclosure）】",
        "下面是团队内置的专项 SOP 目录（平时仅展示目录节省上下文，不要凭猜测套用细节）：",
    ]
    for meta in skills:
        trigger_text = f"（适用场景：{' / '.join(meta.triggers)}）" if meta.triggers else ""
        lines.append(f"- `{meta.name}`：{meta.description}{trigger_text}")
    lines.append(
        "使用规则：只有当用户当前任务明确命中上述某项技能时，先调用 `load_skill(skill_name)` "
        "加载完整规范并严格按规范输出；普通闲聊或未命中任务不要调用 `load_skill`。"
    )
    return "\n".join(lines)


def format_skills_catalog(skills: list[SkillMeta]) -> str:
    """渲染 /skills 终端面板（展示各技能与渐进式披露节省的字符开销）。"""
    root = skills_dir()
    if not skills:
        return f"当前未发现任何技能模块。你可以在 {root}/<技能名>/SKILL.md 中添加自定义技能。"

    directory_prompt = build_skills_directory_prompt(skills)
    total_body_chars = sum(meta.body_chars for meta in skills)
    lines = [f"已安装技能模块（共 {len(skills)} 个 | 目录位置：{root}）："]
    for meta in skills:
        triggers = " / ".join(meta.triggers) if meta.triggers else "无"
        lines.append(f"  - {meta.name}（正文 {meta.body_chars} 字）")
        lines.append(f"      简介：{meta.description}")
        lines.append(f"      触发：{triggers}")
    lines.append(
        f"  渐进式披露开销：常驻目录仅约 {len(directory_prompt)} 字（全部正文合计 {total_body_chars} 字，按需加载才进入上下文）"
    )
    lines.append("  提示：输入 `/skills 技能名` 可零费用预览完整规范（例如 `/skills resume-star`）。")
    return "\n".join(lines)
