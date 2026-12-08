"""会话与消息服务：建会话、查会话、查消息、把内核历史无损落库与还原、跑一轮流式对话。

本文件的第一铁律是**越权防护**：
任何"按 id 查会话"的操作，都必须同时带上当前登录用户的 user_id 作为条件。
否则别人只要把网址里的 id 改一下，就能读到你的聊天记录。

分层规矩：只写业务，不抛 HTTP 异常。
"会话不存在或不属于你"统一返回 None，由 routers/ 翻译成 404。
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any

from agents import Agent
from sqlalchemy import delete, select
from sqlalchemy.orm import Session as OrmSession

from app.db.database import SessionLocal
from app.db.models import Conversation, Message
from app.services import approvals as approval_service
from app.services import model_configs as model_service
from app.services.approvals import PendingApproval
from app.services.team import find_agent
from resumaster.context import compact_history
from resumaster.hitl import ApprovalDecision
from resumaster.runner import StreamEvent, stream_turn

# 新会话的默认标题；第一句话进来时会被自动改成那句话的前 20 个字
DEFAULT_TITLE = "新的对话"


# ================= 防重入锁 =================
# 正在跑的会话：会话 id -> 抢锁的时刻
_RUNNING: dict[int, float] = {}

# 兜底：如果一把锁被占了超过这么久，就当它已经死了。
# （防止"流根本没启动"这种极端情况把会话永久锁死）
_LOCK_STALE_SECONDS = 3600


def acquire_lock(conversation_id: int) -> bool:
    """抢锁：抢到返回 True；上一轮还在跑返回 False（路由据此回 409）。"""
    now = time.monotonic()
    since = _RUNNING.get(conversation_id)
    if since is not None and now - since < _LOCK_STALE_SECONDS:
        return False
    _RUNNING[conversation_id] = now
    return True


def release_lock(conversation_id: int) -> None:
    """放锁：流结束、报错、网页断开时都会调用。"""
    _RUNNING.pop(conversation_id, None)


def is_running(conversation_id: int) -> bool:
    """这个会话是不是正在回答中（正在跑的那一轮还没结束）。"""
    since = _RUNNING.get(conversation_id)
    return since is not None and time.monotonic() - since < _LOCK_STALE_SECONDS


# ================= 会话 =================
def create_conversation(session: OrmSession, user_id: int, title: str = DEFAULT_TITLE) -> Conversation:
    """新建一个会话，归属给指定用户。"""
    conversation = Conversation(user_id=user_id, title=title.strip() or DEFAULT_TITLE)
    session.add(conversation)
    session.commit()
    return conversation


def list_conversations(session: OrmSession, user_id: int) -> list[Conversation]:
    """列出某个用户的全部会话：置顶的排最前，其余按最新在前。

    where(user_id == ...) 就是越权防护：只会查到他自己的会话。
    """
    stmt = (
        select(Conversation)
        .where(Conversation.user_id == user_id)
        .order_by(Conversation.pinned.desc(), Conversation.id.desc())
    )
    return list(session.scalars(stmt))


def reset_receiver(session: OrmSession, user_id: int, conversation_id: int) -> bool:
    """把会话的"接待人"清空，下一轮重新由总控主管接待；会话不属于你就返回 False。

    对应前端的 /home 命令。find_agent() 找不到名字时会自动回总控主管，
    所以这里只要把 last_agent 置空就够了。
    """
    conversation = get_conversation(session, user_id, conversation_id)
    if conversation is None:
        return False
    conversation.last_agent = None
    session.commit()
    return True


def set_pinned(session: OrmSession, user_id: int, conversation_id: int, pinned: bool) -> bool:
    """置顶 / 取消置顶一个会话；会话不属于你就返回 False。"""
    conversation = get_conversation(session, user_id, conversation_id)
    if conversation is None:
        return False
    conversation.pinned = pinned
    session.commit()
    return True


def rename_conversation(
    session: OrmSession, user_id: int, conversation_id: int, title: str
) -> bool:
    """给会话改名字；会话不属于你就返回 False。"""
    conversation = get_conversation(session, user_id, conversation_id)
    if conversation is None:
        return False
    conversation.title = title.strip() or DEFAULT_TITLE
    session.commit()
    return True


def delete_conversation(session: OrmSession, user_id: int, conversation_id: int) -> bool:
    """删除一个会话，连同它里面的全部消息；会话不属于你就返回 False。"""
    conversation = get_conversation(session, user_id, conversation_id)
    if conversation is None:
        return False
    # 先删消息再删会话：否则会留下一堆"没有主人的"聊天记录
    session.execute(delete(Message).where(Message.conversation_id == conversation.id))
    session.delete(conversation)
    session.commit()
    return True


def get_conversation(
    session: OrmSession, user_id: int, conversation_id: int
) -> Conversation | None:
    """按 id 取会话，但**必须同时属于这个用户**；不属于就返回 None。

    两个条件一起查，别人的会话对你来说就是"不存在"。
    """
    stmt = select(Conversation).where(
        Conversation.id == conversation_id,
        Conversation.user_id == user_id,
    )
    return session.scalar(stmt)


# ================= 消息 =================
def list_messages(session: OrmSession, conversation_id: int) -> list[Message]:
    """按时间顺序（id 从小到大）列出某个会话的全部消息。"""
    stmt = select(Message).where(Message.conversation_id == conversation_id).order_by(Message.id)
    return list(session.scalars(stmt))


def _build_rows(conversation_id: int, items: list[dict[str, Any]]) -> list[Message]:
    """把内核 history 的条目变成数据库行（不落库，只组装）。

    item_json 存原始 JSON 全文，保证以后还原时一个字段都不丢；
    role / content 是给网页画气泡用的"提炼版"。
    """
    return [
        Message(
            conversation_id=conversation_id,
            role=_display_role(item),
            content=_display_content(item),
            # ensure_ascii=False：中文原样保存，不变成 \\uXXXX 这种转义
            item_json=json.dumps(item, ensure_ascii=False),
        )
        for item in items
    ]


def append_history(
    session: OrmSession, conversation_id: int, items: list[dict[str, Any]]
) -> list[Message]:
    """把若干历史条目**追加**落库（不清空旧消息）。"""
    rows = _build_rows(conversation_id, items)
    session.add_all(rows)
    session.commit()
    return rows


def replace_history(
    session: OrmSession, conversation_id: int, items: list[dict[str, Any]]
) -> list[Message]:
    """**整段替换**：删掉该会话的旧消息，再按内核最新 history 全部重写。

    为什么整段替换而不是只追加？
    因为内核可能触发"上下文压缩"，history 会变短、内容会变。
    整段替换保证数据库永远和内核眼里的历史一模一样，不会错位。
    """
    session.execute(delete(Message).where(Message.conversation_id == conversation_id))
    rows = _build_rows(conversation_id, items)
    session.add_all(rows)
    session.commit()
    return rows


def load_history(session: OrmSession, conversation_id: int) -> list[dict[str, Any]]:
    """把落库的消息还原成内核能直接吃的 history 列表。"""
    return [json.loads(row.item_json) for row in list_messages(session, conversation_id)]


# ================= 跑一轮流式对话 =================
def _sse(payload: dict[str, Any]) -> str:
    """把一个字典变成一帧 SSE。

    格式：data: {json}\\n\\n —— 帧与帧之间用两个换行隔开，事件类型放在 JSON 的 type 字段里。
    """
    return "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"


def _frame_for(event: StreamEvent) -> str | None:
    """把内核的 StreamEvent 翻译成发给网页的 SSE 帧；不需要转的事件返回 None。

    注意：approval_required 不在这里处理——它需要先造号码牌，
    所以在 stream_chat 的循环里单独处理（见下面）。
    """
    kind = event.kind
    data = event.data

    if kind == "text_delta":
        return _sse({"type": "text", "delta": data["delta"], "agent": data["agent_name"]})

    if kind == "tool_call":
        return _sse(
            {
                "type": "tool_start",
                "agent": data["agent_name"],
                "name": data["name"],
                "arguments": data["arguments"],
            }
        )

    if kind == "tool_output":
        return _sse({"type": "tool_result", "output": data["output"]})

    if kind == "agent_change":
        return _sse({"type": "agent_switch", "from": data["from_agent"], "to": data["to_agent"]})

    if kind == "handoff":
        return _sse({"type": "handoff", "from": data["from_agent"], "to": data["to_agent"]})

    if kind == "context_compacted":
        return _sse(
            {
                "type": "compacted",
                "before_tokens": data["before_tokens"],
                "after_tokens": data["after_tokens"],
                "compacted_turns": data["compacted_turns"],
                "reason": data["reason"],
            }
        )

    if kind == "approval_resolved":
        return _sse(
            {
                "type": "approval_resolved",
                "approved": data["approved"],
                "tool": data["tool_name"],
                "reason": data.get("reason"),
            }
        )

    if kind == "done":
        # last_agent 是 Agent 对象、history 是完整列表，都不能直接塞进 JSON。
        # 这里只发前端需要的：最后是谁在接待 + 最终回答。
        last_agent = data.get("last_agent")
        return _sse(
            {
                "type": "done",
                "last_agent": getattr(last_agent, "name", ""),
                "final_output": str(data.get("final_output") or ""),
            }
        )

    return None  # 未知事件：忽略，不打断流


def _persist(
    session: OrmSession,
    conversation_id: int,
    items: list[dict[str, Any]],
    agent_name: str | None,
    user_text: str,
) -> None:
    """一轮结束后落库：整段替换历史 + 记住谁在接待 + 第一句话当标题。"""
    replace_history(session, conversation_id, items)

    conversation = session.get(Conversation, conversation_id)
    if conversation is None:
        return
    if agent_name:
        conversation.last_agent = agent_name  # 下一轮继续由他接待
    if conversation.title == DEFAULT_TITLE:
        conversation.title = user_text.strip()[:20] or DEFAULT_TITLE
    session.commit()


def _build_user_item(text: str, images: list[str] | None) -> dict[str, Any]:
    """把"一句话 + 几张图"拼成内核能吃的输入。

    没有图时就是最普通的 {"role": "user", "content": "..."}；
    有图时 content 变成"内容块"的列表：文字块用 input_text，图片块用 input_image。
    （SDK 会自动把 input_image 翻译成 Chat Completions 的 image_url。）
    """
    if not images:
        return {"role": "user", "content": text}
    blocks: list[dict[str, Any]] = [{"type": "input_text", "text": text}]
    blocks.extend({"type": "input_image", "image_url": url} for url in images)
    return {"role": "user", "content": blocks}


async def stream_chat(
    conversation_id: int,
    history: list[dict[str, Any]],
    user_text: str,
    team: dict[str, Agent],
    user_id: int,
    context_window: int | None = None,
    images: list[str] | None = None,
) -> AsyncIterator[str]:
    """跑一轮对话，把内核事件转成 SSE 帧一帧帧吐给浏览器。

    四个必须记住的实现细节（照抄样板 + HANDOFF 重点强调）：
    1. 在生成器里**单独开数据库 session** —— 请求级的那个依赖可能在流结束前就被回收，
       否则会表现为"刷新后历史没了"；
    2. **落库放 finally** —— 中途报错也不丢已经产生的消息；
    3. 异常一律转成 error 事件，**绝不静默断流**；流末尾永远补一帧 end；
    4. 审批号码牌在这里造、在这里等；流结束时还要**放掉防重入锁**、**清掉挂起的审批**。
    """
    stream_session = SessionLocal()  # 细节 1：自己开窗口，不用请求级的

    final_history: list[dict[str, Any]] | None = None
    final_agent_name: str | None = None

    # 当前这张号码牌。内核是"先给事件、紧接着才调 handler"，所以先在这里准备好
    current_ticket: PendingApproval | None = None

    # 上一轮是谁在接待？按名字从团队里找回来；没存过就由总控主管接待
    conversation = stream_session.get(Conversation, conversation_id)
    starting_agent = find_agent(team, conversation.last_agent if conversation else None)

    # 这一轮喂给内核的输入 = 以前的历史 + 用户刚说的这句话（可能还带了几张图）
    turn_input: list[Any] = history + [_build_user_item(user_text, images)]

    async def approval_handler(interruption: Any) -> ApprovalDecision:
        """内核遇到高风险工具时调用它，并**等**它返回决定。

        号码牌在收到 approval_required 事件时已经造好了，这里只负责"等用户点按钮"。
        """
        ticket = current_ticket
        if ticket is None:
            return ApprovalDecision(approved=False, reason="审批通道未就绪，安全起见已自动拒绝。")
        return await approval_service.wait(ticket)

    try:
        # 用户在界面上指定了"上下文窗口"：按它的 60% 当压缩阈值，自己先压一次，
        # 然后关掉内核的自动压缩（内核的阈值是写死在配置里的，不适合自定义模型）。
        auto_compact = True
        if context_window:
            compaction = await compact_history(
                turn_input, max_tokens=model_service.compact_threshold(context_window)
            )
            if compaction.compacted:
                turn_input = compaction.history
                yield _sse(
                    {
                        "type": "compacted",
                        "before_tokens": compaction.before_tokens,
                        "after_tokens": compaction.after_tokens,
                        "compacted_turns": compaction.compacted_turns,
                        "reason": compaction.reason,
                    }
                )
            auto_compact = False

        async for event in stream_turn(
            starting_agent,
            turn_input,
            approval_handler=approval_handler,
            auto_compact=auto_compact,
        ):
            if event.kind == "approval_required":
                # 趁"内核给完事件、还没调 handler"的空档：造号码牌 + 推给网页
                ticket = approval_service.create(
                    conversation_id=conversation_id,
                    user_id=user_id,
                    tool_name=event.data["tool_name"],
                    agent_name=event.data["agent_name"],
                    arguments=event.data["arguments"],
                )
                current_ticket = ticket
                yield _sse(
                    {
                        "type": "approval_required",
                        "approval_id": ticket.approval_id,
                        "tool": ticket.tool_name,
                        "agent": ticket.agent_name,
                        "arguments": ticket.arguments,
                        "risk": ticket.risk,
                    }
                )
                continue

            frame = _frame_for(event)
            if frame is not None:
                yield frame
            if event.kind == "done":
                final_history = event.data["history"]
                final_agent_name = getattr(event.data.get("last_agent"), "name", None)
    except Exception as exc:  # 细节 3：任何异常都变成 error 帧，前端不会一直转圈
        yield _sse({"type": "error", "message": f"服务异常：{exc}"})
    finally:
        try:
            # 细节 2：落库放 finally。
            # 如果这轮没跑完（没收到 done），也至少把"历史 + 用户这句话"存下来，不丢用户的话。
            _persist(
                stream_session,
                conversation_id,
                final_history if final_history is not None else turn_input,
                final_agent_name,
                user_text,
            )
        finally:
            stream_session.close()
            # 细节 4：不管怎么结束的，都要收尾
            approval_service.cancel_conversation(conversation_id)  # 别让审批一直挂着
            release_lock(conversation_id)  # 放锁，下一条消息才能发

    yield _sse({"type": "end"})  # 永远补一帧 end，告诉前端"流结束了"


# ================= 显示用的小工具 =================
def _display_role(item: dict[str, Any]) -> str:
    """从历史条目里提炼"谁说的"，给网页画气泡用。

    普通消息自带 role；工具调用 / 工具结果这类条目没有 role，只有 type，
    这里把它们翻译成前端能看懂的名字。
    """
    role = item.get("role")
    if role:
        return str(role)
    item_type = str(item.get("type", ""))
    if item_type == "function_call":
        return "tool_call"  # AI 决定要调用某个工具
    if item_type == "function_call_output":
        return "tool"  # 工具执行完返回的结果
    return item_type or "unknown"


def _display_content(item: dict[str, Any]) -> str:
    """从历史条目里提炼"文字正文"，给网页显示用（不保证完整，完整内容看 item_json）。"""
    content = item.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        # 有些条目的 content 是"块"的列表，例如 [{"type": "text", "text": "你好"}]
        text = "".join(block.get("text", "") for block in content if isinstance(block, dict))
        # 图片块没有文字：给网页一个提示，让人知道这条消息当时带了图
        image_count = sum(
            1
            for block in content
            if isinstance(block, dict) and block.get("type") in ("input_image", "image_url")
        )
        if image_count:
            text += f"（附 {image_count} 张图片）"
        return text
    if content is None:
        # 工具结果型条目把文字放在 output 里
        output = item.get("output")
        if isinstance(output, str):
            return output
        return ""
    return str(content)
