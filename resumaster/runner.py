"""流式运行层（支持多智能体实时流式输出 + 人机协同中断恢复 + 自动上下文压缩）。

核心设计思路：
把 OpenAI Agents SDK 较底层的流式事件与审批中断，翻译成统一的业务事件（StreamEvent）：
- context_compacted : 短期对话超出阈值，已自动将早期轮次压缩为结构化滚动摘要
- agent_change      : 当前接待的智能体发生变化（例如交接给了面试辅导导师）
- tool_call         : 智能体正在调用工具或向子专员派活
- tool_output       : 工具或子专员返回了执行结果
- handoff           : 发生了团队成员之间的对话交接
- approval_required : 命中高风险工具，已自动暂停，等待人类审批
- approval_resolved : 人类完成审批（同意 / 拒绝并附带纠偏意见），即将恢复执行
- text_delta        : 大模型实时吐出的一小块回答文本（逐字流式输出）
- done              : 本轮彻底结束，带回最新的历史记录与当前接待智能体

这样写的好处：
- 现在 main.py 传入终端审批回调（input y/n），实现命令行人机协同；
- 以后阶段二做 Web 外壳时，只需换成前端弹窗审批（甚至把 RunState.to_json() 存库等待点击），
  resumaster 核心完全不用改！
"""

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from agents import Agent, Runner
from agents.items import ToolApprovalItem
from agents.stream_events import (
    AgentUpdatedStreamEvent,
    RawResponsesStreamEvent,
    RunItemStreamEvent,
)
from openai.types.responses import ResponseTextDeltaEvent

from resumaster.context import compact_history
from resumaster.hitl import ApprovalDecision

ApprovalHandler = Callable[[ToolApprovalItem], Awaitable[ApprovalDecision]]


@dataclass(slots=True)
class StreamEvent:
    """统一对外暴露的流式事件。"""

    kind: str
    data: dict[str, Any] = field(default_factory=dict)


async def stream_turn(
    starting_agent: Agent,
    turn_input: str | list[Any],
    *,
    max_turns: int = 15,
    approval_handler: ApprovalHandler | None = None,
    auto_compact: bool = True,
) -> AsyncIterator[StreamEvent]:
    """以流式方式执行一轮智能体对话，支持长对话自动上下文压缩与高风险审批断点恢复。"""
    current_input: Any = turn_input
    active_agent_name = starting_agent.name

    # 0. 进入推理前先检查短期历史长度：超阈值时自动按轮次压缩早期对话，保留最新问题与近期轮次
    if auto_compact and isinstance(current_input, list):
        compaction = await compact_history(current_input)
        if compaction.compacted:
            current_input = compaction.history
            yield StreamEvent(
                "context_compacted",
                {
                    "before_tokens": compaction.before_tokens,
                    "after_tokens": compaction.after_tokens,
                    "before_turns": compaction.before_turns,
                    "after_turns": compaction.after_turns,
                    "compacted_turns": compaction.compacted_turns,
                    "used_fallback": compaction.used_fallback,
                    "reason": compaction.reason,
                    "summary": compaction.summary,
                },
            )

    while True:
        streamed = Runner.run_streamed(starting_agent, current_input, max_turns=max_turns)

        async for event in streamed.stream_events():
            # 1. 原始模型增量输出 -> 提取真正的回答文本块（delta），实现逐字打字机效果
            if isinstance(event, RawResponsesStreamEvent):
                if isinstance(event.data, ResponseTextDeltaEvent) and event.data.delta:
                    yield StreamEvent(
                        "text_delta",
                        {"delta": event.data.delta, "agent_name": active_agent_name},
                    )
                continue

            # 2. 接待智能体切换（例如从 ResuMaster总控主管 交接给 面试辅导导师）
            if isinstance(event, AgentUpdatedStreamEvent):
                new_name = event.new_agent.name
                if new_name != active_agent_name:
                    old_name = active_agent_name
                    active_agent_name = new_name
                    yield StreamEvent("agent_change", {"from_agent": old_name, "to_agent": new_name})
                continue

            # 3. 过程节点事件：工具调用、工具返回、交接
            if isinstance(event, RunItemStreamEvent):
                if event.name == "tool_called":
                    raw = event.item.raw_item
                    yield StreamEvent(
                        "tool_call",
                        {
                            "agent_name": active_agent_name,
                            "name": getattr(raw, "name", "unknown"),
                            "arguments": getattr(raw, "arguments", ""),
                        },
                    )
                elif event.name == "tool_output":
                    yield StreamEvent(
                        "tool_output",
                        {
                            "agent_name": active_agent_name,
                            "output": str(getattr(event.item, "output", "")),
                        },
                    )
                elif event.name == "handoff_occured":
                    target = getattr(event.item, "target_agent", None)
                    yield StreamEvent(
                        "handoff",
                        {
                            "from_agent": active_agent_name,
                            "to_agent": getattr(target, "name", "专员"),
                        },
                    )

        # 4. 检查本段流式执行是否因为“高风险工具需要审批”而暂停
        interruptions = list(streamed.interruptions)
        if not interruptions:
            break

        # 导出当前运行快照（RunState），逐条收集人类审批决议后再从断点恢复执行
        state = streamed.to_state()
        for interruption in interruptions:
            tool_name = interruption.name or "unknown"
            requester = getattr(getattr(interruption, "agent", None), "name", active_agent_name)
            yield StreamEvent(
                "approval_required",
                {
                    "tool_name": tool_name,
                    "agent_name": requester,
                    "arguments": interruption.arguments or "{}",
                    "interruption": interruption,
                },
            )

            if approval_handler is None:
                decision = ApprovalDecision(
                    approved=False,
                    reason="当前未开启人工审批交互，安全起见已自动拒绝该高风险操作。",
                )
            else:
                decision = await approval_handler(interruption)

            if decision.approved:
                state.approve(interruption, always_approve=decision.always_approve)
                yield StreamEvent(
                    "approval_resolved",
                    {
                        "approved": True,
                        "tool_name": tool_name,
                        "always_approve": decision.always_approve,
                    },
                )
            else:
                reject_reason = (
                    decision.reason.strip()
                    or "用户拒绝执行该高风险操作，请尊重用户决定并询问是否需要替代方案。"
                )
                state.reject(interruption, rejection_message=reject_reason)
                yield StreamEvent(
                    "approval_resolved",
                    {
                        "approved": False,
                        "tool_name": tool_name,
                        "reason": reject_reason,
                    },
                )

        # 把带着审批结论的 RunState 喂回 Runner.run_streamed，从断点继续跑！
        current_input = state

    # 5. 本轮彻底结束，把最新历史与最终负责的 Agent 返回给调用方
    yield StreamEvent(
        "done",
        {
            "final_output": streamed.final_output,
            "last_agent": streamed.last_agent,
            "history": streamed.to_input_list(),
        },
    )
