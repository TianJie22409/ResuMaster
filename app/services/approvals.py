"""人工审批的「等候室」：号码牌 + asyncio.Future + 兜底。

为什么需要它：
内核 stream_turn 遇到高风险工具时，会**先 yield 一个 approval_required 事件**，
**然后**才调用 approval_handler 并 await 它的返回值。
外壳就利用这两步之间的空档做文章：
  1. 收到事件 → 造一张号码牌 + 一个空盒子 Future，把号码牌推给网页；
  2. handler 被调用 → await 空盒子（整条流就停在这里，不结束、不断开）；
  3. 用户在网页点按钮 → 往盒子里放结果 → 等待的人立刻被唤醒 → 把决定交回内核。

分层规矩：只写业务，不抛 HTTP 异常。
号码牌不存在 / 不属于你 → LookupError / PermissionError（路由翻译成 404）；
已经处理过 → RuntimeError（路由翻译成 409）。
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field

from app.config import settings
from resumaster.hitl import ApprovalDecision, get_risk_description

# 已经处理完的号码牌还要留一会儿（这样"重复提交"才能回 409），超过这个秒数就清掉
_RESOLVED_KEEP_SECONDS = 600


@dataclass
class PendingApproval:
    """一张挂起的审批 = 号码牌 + 一个等结果的空盒子。"""

    approval_id: str
    conversation_id: int
    user_id: int  # 谁的审批（越权防护靠它）
    tool_name: str
    agent_name: str
    arguments: str
    risk: str  # 内核给的"人话版风险说明"
    future: asyncio.Future  # 空盒子：等用户放结果进来
    created_at: float = field(default_factory=time.monotonic)
    resolved: bool = False  # 是否已经处理完


# 所有号码牌（挂起的 + 刚处理完的）
_PENDING: dict[str, PendingApproval] = {}


def _prune() -> None:
    """清掉太久以前就处理完的号码牌，防止字典无限变大。"""
    now = time.monotonic()
    for approval_id, pending in list(_PENDING.items()):
        if pending.resolved and now - pending.created_at > _RESOLVED_KEEP_SECONDS:
            _PENDING.pop(approval_id, None)


def create(
    conversation_id: int,
    user_id: int,
    tool_name: str,
    agent_name: str,
    arguments: str,
) -> PendingApproval:
    """造一张号码牌，放进等候室。"""
    _prune()
    # create_future() 必须在事件循环里调用（我们本来就在异步请求里）
    loop = asyncio.get_running_loop()
    pending = PendingApproval(
        approval_id=uuid.uuid4().hex,  # 随机号码牌，猜不出来
        conversation_id=conversation_id,
        user_id=user_id,
        tool_name=tool_name,
        agent_name=agent_name,
        arguments=arguments,
        risk=get_risk_description(tool_name),
        future=loop.create_future(),
    )
    _PENDING[pending.approval_id] = pending
    return pending


def list_pending(user_id: int) -> list[PendingApproval]:
    """列出某个用户还挂着的审批（网页刷新后靠它把弹窗找回来）。"""
    return [p for p in _PENDING.values() if p.user_id == user_id and not p.resolved]


def _finish(pending: PendingApproval, decision: ApprovalDecision) -> None:
    """把结果放进空盒子，并标记为已处理。"""
    pending.resolved = True
    # 盒子可能已经被超时取消掉了，那就只标记、不再放结果
    if not pending.future.done():
        pending.future.set_result(decision)


def resolve(approval_id: str, user_id: int, decision: ApprovalDecision) -> None:
    """用户提交了审批结果：放进空盒子，唤醒正在等的人。"""
    pending = _PENDING.get(approval_id)
    if pending is None:
        raise LookupError("审批不存在")
    if pending.user_id != user_id:
        raise PermissionError("无权处理该审批")
    if pending.resolved:
        raise RuntimeError("该审批已经处理过")
    _finish(pending, decision)


def cancel_conversation(conversation_id: int) -> int:
    """把某个会话下还挂着的审批全部按「拒绝」处理。

    什么时候调用：流结束或网页断开时。否则内核会一直等下去，白白占着这个会话。
    """
    count = 0
    for pending in list(_PENDING.values()):
        if pending.conversation_id == conversation_id and not pending.resolved:
            _finish(
                pending,
                ApprovalDecision(approved=False, reason="网页连接已断开，审批自动拒绝。"),
            )
            count += 1
    return count


async def wait(pending: PendingApproval) -> ApprovalDecision:
    """等用户点按钮；到时间还没点就按「拒绝」处理。

    注意：这里返回的决定会直接交回内核，内核据此继续跑（放行或带着意见重试）。
    """
    try:
        return await asyncio.wait_for(pending.future, timeout=settings.approval_timeout)
    except asyncio.TimeoutError:
        decision = ApprovalDecision(
            approved=False,
            reason=f"审批超过 {settings.approval_timeout} 秒未响应，已自动拒绝。",
        )
        _finish(pending, decision)
        return decision
