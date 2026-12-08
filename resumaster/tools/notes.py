"""本地求职与学习笔记工具：把你的面试笔记、简历要点、岗位分析存成本地 Markdown 文件。

安全边界设计（数字员工必备意识）：
所有读写操作都被严格限制在 ResuMaster/data/notes/ 目录内，
会自动清洗标题里的斜杠和特殊符号，防止 Agent 误操作电脑上其他目录的文件。
"""

import re
from datetime import datetime
from pathlib import Path
from typing import Any

from agents import function_tool

from resumaster.config import get_settings
from resumaster.hitl import require_approval_if_note_exists


def _notes_dir() -> Path:
    """获取笔记目录路径，并确保目录存在。"""
    notes_dir = get_settings().data_dir / "notes"
    notes_dir.mkdir(parents=True, exist_ok=True)
    return notes_dir


def _safe_note_path(title: str) -> Path:
    """把笔记标题清洗成安全的文件名，确保文件一定落在 data/notes/ 目录内。"""
    cleaned = re.sub(r'[\\/:*?"<>|]+', "_", title.strip()).strip(". ")
    if not cleaned:
        cleaned = "未命名笔记"
    return _notes_dir() / f"{cleaned}.md"


def note_exists(title: str) -> bool:
    """检查指定标题的本地笔记是否已经存在（供动态审批策略判断是否为覆盖写入）。"""
    return _safe_note_path(title).exists()


@function_tool(strict_mode=False, needs_approval=require_approval_if_note_exists)
def save_note(title: str, content: str) -> dict[str, Any]:
    """保存或更新一篇本地 Markdown 格式的学习/求职笔记（覆盖已有笔记时会触发人工审批）。

    Args:
        title: 笔记标题，例如“AI_Agent面试高频题”或“某厂实习JD分析”。
        content: 笔记正文内容（支持 Markdown 格式）。
    """
    path = _safe_note_path(title)
    path.write_text(content, encoding="utf-8")
    return {
        "message": "笔记已保存",
        "title": path.stem,
        "path": str(path),
        "length": len(content),
    }


@function_tool(strict_mode=False)
def list_notes() -> dict[str, Any]:
    """列出本地已保存的所有学习与求职笔记标题。"""
    notes = []
    for path in sorted(_notes_dir().glob("*.md")):
        updated_at = datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        notes.append({"title": path.stem, "updated_at": updated_at})
    return {"count": len(notes), "notes": notes}


@function_tool(strict_mode=False)
def read_note(title: str) -> dict[str, Any]:
    """读取指定标题的本地学习/求职笔记内容。

    Args:
        title: 笔记标题（可先通过 list_notes 查看已有标题）。
    """
    path = _safe_note_path(title)
    if not path.exists():
        return {"error": f"没有找到名为「{title}」的笔记"}
    content = path.read_text(encoding="utf-8")
    return {"title": path.stem, "content": content}
