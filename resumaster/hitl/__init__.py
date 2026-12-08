"""人机协同（Human-in-the-Loop）审批模块。"""

from resumaster.hitl.policy import (
    RISK_DESCRIPTIONS,
    ApprovalDecision,
    format_approval_card,
    get_risk_description,
    is_risky_mcp_tool_name,
    require_approval_for_mcp_tool,
    require_approval_if_note_exists,
)

__all__ = [
    "ApprovalDecision",
    "RISK_DESCRIPTIONS",
    "format_approval_card",
    "get_risk_description",
    "is_risky_mcp_tool_name",
    "require_approval_for_mcp_tool",
    "require_approval_if_note_exists",
]
