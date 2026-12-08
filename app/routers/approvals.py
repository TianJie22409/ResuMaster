"""审批路由：提交审批结果、查看还在等的审批。

服务员只做三件事：收参数、取当前用户、调 service。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from app.db.models import User
from app.routers.auth import current_user
from app.schemas.dto import ApprovalDTO
from app.schemas.vo import ApprovalVO, OkVO
from app.services import approvals as approval_service
from resumaster.hitl import ApprovalDecision

router = APIRouter(prefix="/api/approvals", tags=["审批"])


@router.get("/pending", response_model=list[ApprovalVO], summary="我还在等的审批")
def pending(user: User = Depends(current_user)):
    """网页刷新后调用它，把还挂着的审批弹窗找回来。"""
    return [
        ApprovalVO(
            approval_id=p.approval_id,
            conversation_id=p.conversation_id,
            tool=p.tool_name,
            agent=p.agent_name,
            arguments=p.arguments,
            risk=p.risk,
        )
        for p in approval_service.list_pending(user.id)
    ]


@router.post("/{approval_id}", response_model=OkVO, summary="提交审批结果")
def decide(approval_id: str, body: ApprovalDTO, user: User = Depends(current_user)):
    # 把网页传来的动作翻译成内核认得的 ApprovalDecision
    if body.action == "approve":
        decision = ApprovalDecision(approved=True)
    elif body.action == "always":
        decision = ApprovalDecision(approved=True, always_approve=True)  # 本次对话不再拦
    else:
        # 拒绝时把用户写的意见带上：内核会把它当成"纠偏指示"反馈给 AI
        reason = body.reason.strip() or "用户拒绝了该高风险操作。"
        decision = ApprovalDecision(approved=False, reason=reason)

    try:
        approval_service.resolve(approval_id, user.id, decision)
    except (LookupError, PermissionError) as exc:
        # 不存在 / 不是你的 → 一律 404（不泄露"这个号码牌其实存在"）
        raise HTTPException(status_code=404, detail="审批不存在或已失效") from exc
    except RuntimeError as exc:
        # 重复提交（比如手快点了两下）
        raise HTTPException(status_code=409, detail="该审批已经处理过") from exc

    return OkVO(detail="已提交")
