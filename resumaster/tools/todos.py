"""求职与学习待办管理工具：用本地 JSON 文件持久化保存你的任务清单。

数据保存在 ResuMaster/data/todos.json（已在 .gitignore 里排除，不会泄露个人隐私）。
包含 4 个工具：新增、查看、完成、删除。
（其中 delete_todo 属于破坏性操作，到第 6 关“人机协同”时，我们会给它加上人工审批刹车！）
"""

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from agents import function_tool

from resumaster.config import get_settings

# 线程锁：防止大模型并行添加/修改多条待办时互相覆盖文件
_TODOS_LOCK = threading.Lock()


def _todos_file() -> Path:
    """获取待办数据文件路径，并确保 data/ 目录存在。"""
    data_dir = get_settings().data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "todos.json"


def _load_todos() -> list[dict[str, Any]]:
    path = _todos_file()
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def _save_todos(items: list[dict[str, Any]]) -> None:
    path = _todos_file()
    path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


@function_tool(strict_mode=False)
def add_todo(title: str, category: str = "学习", due_date: str = "") -> dict[str, Any]:
    """新增一条求职或学习待办事项，并保存到本地。

    Args:
        title: 待办事项的具体内容，例如“复习 Transformer 面试题”或“优化简历项目经历”。
        category: 分类标签，推荐填“学习”、“简历”、“投递”、“面试”或“其他”。
        due_date: 可选的截止日期，格式如 2026-12-10；没有明确日期就留空字符串。
    """
    with _TODOS_LOCK:
        items = _load_todos()
        next_id = max((item["id"] for item in items), default=0) + 1
        new_item = {
            "id": next_id,
            "title": title.strip(),
            "category": category.strip() or "学习",
            "due_date": due_date.strip(),
            "status": "pending",
            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        items.append(new_item)
        _save_todos(items)
    return {"message": "已添加待办", "todo": new_item}


@function_tool(strict_mode=False)
def list_todos(status: str = "all") -> dict[str, Any]:
    """查看本地保存的求职/学习待办列表。

    Args:
        status: 筛选状态，可选 "all"（全部）、"pending"（未完成）、"done"（已完成）。
    """
    with _TODOS_LOCK:
        items = _load_todos()
    if status in {"pending", "done"}:
        filtered = [item for item in items if item["status"] == status]
    else:
        filtered = items
    return {"count": len(filtered), "todos": filtered}


@function_tool(strict_mode=False)
def complete_todo(todo_id: int) -> dict[str, Any]:
    """把指定编号（id）的待办事项标记为已完成。

    Args:
        todo_id: 待办的整数编号（可先通过 list_todos 查询确认）。
    """
    with _TODOS_LOCK:
        items = _load_todos()
        for item in items:
            if item["id"] == todo_id:
                item["status"] = "done"
                item["completed_at"] = datetime.now().strftime("%Y-%m-%d %H:%M")
                _save_todos(items)
                return {"message": f"编号 {todo_id} 已标记完成", "todo": item}
    return {"error": f"没有找到编号为 {todo_id} 的待办"}


@function_tool(strict_mode=False, needs_approval=True)
def delete_todo(todo_id: int) -> dict[str, Any]:
    """删除指定编号（id）的待办事项（高风险不可逆操作，执行前会触发人工审批）。

    Args:
        todo_id: 要删除的待办整数编号。
    """
    with _TODOS_LOCK:
        items = _load_todos()
        remaining = [item for item in items if item["id"] != todo_id]
        if len(remaining) == len(items):
            return {"error": f"没有找到编号为 {todo_id} 的待办"}
        _save_todos(remaining)
    return {"message": f"已删除编号为 {todo_id} 的待办"}
