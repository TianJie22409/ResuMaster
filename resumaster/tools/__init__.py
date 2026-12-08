"""工具箱总出口：集中管理求职与学习助理可用的工具。

这样分装的好处：
- 现在（单 Agent 阶段）可以直接把 BASIC_TOOLS 一股脑挂给主助理；
- 到了第 4 关（多智能体协作），可以按分工拆分：
  比如“任务专员”只拿 TODO_TOOLS，“资料整理专员”只拿 NOTE_TOOLS。
"""

from resumaster.tools.clock import get_current_time
from resumaster.tools.self_info import get_model_info
from resumaster.tools.notes import list_notes, read_note, save_note
from resumaster.tools.todos import add_todo, complete_todo, delete_todo, list_todos
from resumaster.tools.web import (
    WEB_TOOLS,
    fetch_page,
    fetch_page_logged_in,
    list_web_sessions,
)

TODO_TOOLS = [add_todo, list_todos, complete_todo, delete_todo]
NOTE_TOOLS = [save_note, list_notes, read_note]
BASIC_TOOLS = [get_current_time, get_model_info, *TODO_TOOLS, *NOTE_TOOLS]

__all__ = [
    "BASIC_TOOLS",
    "NOTE_TOOLS",
    "TODO_TOOLS",
    "WEB_TOOLS",
    "add_todo",
    "complete_todo",
    "delete_todo",
    "fetch_page",
    "fetch_page_logged_in",
    "get_current_time",
    "get_model_info",
    "list_notes",
    "list_todos",
    "list_web_sessions",
    "read_note",
    "save_note",
]
