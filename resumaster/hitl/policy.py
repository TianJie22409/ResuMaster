"""人机协同（Human-in-the-Loop, HITL）审批策略与数据结构。

核心工程理念——按风险分级管控：
- 低风险（只读查询、新增记录）：自动放行，保持高效；
- 高风险（不可逆删除、覆盖已有文件、未来对接 MCP 投简历/发邮件）：自动暂停，等人类审批或纠偏。

支持两种审批开关：
1. 静态必拦（needs_approval=True）：如 delete_todo、delete_memory；
2. 动态按条件拦（传入异步判断函数）：如 save_note 新建不拦，仅当目标笔记已存在、即将覆盖旧内容时才拦！
"""

from dataclasses import dataclass
from typing import Any

from agents import RunContextWrapper
from agents.items import ToolApprovalItem

RISK_DESCRIPTIONS: dict[str, str] = {
    "delete_todo": "永久删除一条待办事项，删除后无法恢复",
    "delete_memory": "永久删除一条长期记忆档案，删除后团队将遗忘该信息",
    "save_note": "目标笔记已存在，继续执行将覆盖原有笔记内容",
    "delete_knowledge_doc": "永久删除知识库中的一份文档及其全部切块，删除后需重新导入才能恢复",
}

# 外部 MCP 工具通用风险关键词：命中写/发/改/删/授权类操作时，自动触发人工审批
_RISKY_MCP_KEYWORDS = (
    "create",
    "update",
    "delete",
    "remove",
    "send",
    "reply",
    "patch",
    "import",
    "write",
    "batch",
    "permission",
    "add",
    "edit",
)


@dataclass(slots=True)
class ApprovalDecision:
    """人类对一次高风险操作的审批结果。"""

    approved: bool
    reason: str = ""
    always_approve: bool = False


def get_risk_description(tool_name: str) -> str:
    """根据工具名返回通俗易懂的风险提示（同时覆盖本地工具与外部飞书等 MCP 工具）。"""
    if tool_name in RISK_DESCRIPTIONS:
        return RISK_DESCRIPTIONS[tool_name]

    lower = tool_name.lower()
    if "message" in lower or "im" in lower or "chat" in lower:
        return "即将通过外部 MCP 发送飞书消息或修改会话，发出后对方将立即看到"
    if "bitable" in lower or "record" in lower:
        return "即将通过外部 MCP 新增或修改飞书多维表格数据"
    if "docx" in lower or "doc" in lower or "drive" in lower or "wiki" in lower:
        return "即将通过外部 MCP 写入飞书云文档或变更协作权限"
    if "mail" in lower or "email" in lower:
        return "即将通过外部 MCP 发送邮件，发出后无法撤回"
    return "涉及数据变更或外部副作用的高风险操作"


def is_risky_mcp_tool_name(tool_name: str, annotations: Any = None) -> bool:
    """判断一个外部 MCP 工具是否属于需要人工审批的高风险写/发操作。"""
    if annotations is not None:
        if getattr(annotations, "destructiveHint", None) is True:
            return True
        if getattr(annotations, "readOnlyHint", None) is True:
            return False

    lower = tool_name.lower()
    return any(keyword in lower for keyword in _RISKY_MCP_KEYWORDS)


def require_approval_for_mcp_tool(
    _ctx: RunContextWrapper[Any],
    _agent: Any,
    mcp_tool: Any,
) -> bool:
    """传给 OpenAI Agents SDK MCPServer(require_approval=...) 的动态审批策略。

    只读查询（list / get / search / rawContent 等）自动放行；
    外部写/发/改/删操作（发飞书消息、改多维表格、导文档、加权限等）一律先拦下让老板拍板！
    """
    tool_name = str(getattr(mcp_tool, "name", ""))
    annotations = getattr(mcp_tool, "annotations", None)
    return is_risky_mcp_tool_name(tool_name, annotations)


def format_approval_card(interruption: ToolApprovalItem) -> str:
    """把 SDK 的中断请求格式化成清晰的终端审批确认单。"""
    tool_name = interruption.name or "unknown"
    agent_name = getattr(getattr(interruption, "agent", None), "name", "智能体")
    args = interruption.arguments or "{}"
    risk = get_risk_description(tool_name)
    return "\n".join(
        [
            "",
            "=" * 64,
            "  [人工审批拦截] 检测到高风险操作，已暂停执行",
            f"  发起成员：{agent_name}",
            f"  目标工具：{tool_name}",
            f"  风险说明：{risk}",
            f"  调用参数：{args}",
            "=" * 64,
        ]
    )


async def require_approval_if_note_exists(
    _ctx: RunContextWrapper[Any],
    params: dict[str, Any],
    _call_id: str,
) -> bool:
    """动态审批策略：新建笔记直接放行，仅当覆盖已有笔记时触发人工审批。"""
    # 延迟导入，避免 tools/notes.py 与 hitl/policy.py 循环依赖
    from resumaster.tools.notes import note_exists

    title = str(params.get("title", ""))
    return note_exists(title)
