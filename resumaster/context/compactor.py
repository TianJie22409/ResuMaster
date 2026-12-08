"""短期对话上下文压缩器（Context Compaction）。

为什么需要这一层？
随着对话轮数增加 + 工具返回（检索片段、长笔记、飞书文档）不断堆积，短期记忆 history 会越来越胖：
1. Token 费用线性上涨、响应越来越慢；
2. 早期闲聊和冗长工具输出会稀释大模型对当前目标的注意力（Lost in the Middle）；
3. 超过模型上下文窗口时会直接报错。

为什么不直接用 OpenAI 官方的 Responses Compaction API？
因为国产/第三方 OpenAI 兼容模型（MiniMax、DeepSeek、硅基流动等）走的是通用 Chat Completions 接口，
不支持 Responses API 服务端压缩；自己实现客户端压缩，反而做到厂商中立、可控透明。

核心安全原则（工程上最容易踩的坑）：
1. 必须按「完整对话轮次（从 role=user 开始）」切分，绝不能在 function_call 和 function_call_output 中间腰斩；
2. 压缩摘要以「user 摘要 + assistant 确认」锚点对放在开头，满足所有大模型严格的 user/assistant 交替角色要求；
3. 支持滚动再压缩：第二次触发时自动识别旧摘要并合并更新，不会叠出一堆嵌套摘要；
4. 摘要模型抖动时自动退化为本地规则摘要兜底，绝不拖垮主对话。
"""

import json
import math
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from openai import AsyncOpenAI

from resumaster.config import get_settings

SUMMARY_HEADER = "【系统自动生成的早期对话压缩摘要（仅供参考，并非用户最新发言）】"
SUMMARY_ACK = "好的，我已了解以上早期对话的核心背景与结论，下面继续处理你的最新问题。"

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_SUMMARIZER_TIMEOUT_SECONDS = 45.0

SummarizerFn = Callable[[str, str], Awaitable[str]]

_COMPACTION_SYSTEM_PROMPT = """你是一名严谨的对话上下文压缩专员。
你的任务是将较早的对话记录压缩成一份简洁、高密度的中文结构化摘要，方便 AI 助理在忘记原文细节后依然能无缝继续服务用户。

请严格遵守以下要求：
1. 如果提供了「已有早期摘要」，请把它和「新增待压缩对话」融合成一份统一的最新摘要，去除过时或重复信息；
2. 必须保留所有关键硬事实：人名、公司/岗位名、具体数字、文件路径、待办编号（#1/#2）、知识库文档编号、计划进度、用户明确做出的决定或偏好；
3. 忽略寒暄、重复确认、大段无用原文与失败重试过程；
4. 严格按以下四个小节输出（某节无内容可写“无”），总字数控制在 500 字以内：

### 1. 核心目标与背景
...
### 2. 已确认的关键事实与结论
...
### 3. 已执行的操作与工具结果
...
### 4. 未完成事项与待跟进问题
..."""


@dataclass(slots=True)
class ContextStats:
    """当前短期对话上下文的统计快照（供 /context 面板与触发判断使用）。"""

    turn_count: int
    item_count: int
    estimated_tokens: int
    max_tokens: int
    max_turns: int
    has_summary: bool
    summary_text: str
    tool_output_chars: int

    @property
    def usage_ratio(self) -> float:
        if self.max_tokens <= 0:
            return 0.0
        return self.estimated_tokens / self.max_tokens


@dataclass(slots=True)
class CompactionResult:
    """一次上下文压缩检查/执行的结果。"""

    history: list[Any]
    compacted: bool
    before_tokens: int
    after_tokens: int
    before_turns: int
    after_turns: int
    compacted_turns: int = 0
    summary: str = ""
    used_fallback: bool = False
    reason: str = ""


def estimate_text_tokens(text: str) -> int:
    """零依赖估算中英文混合文本的 Token 数（中文约 0.8 token/字，英文/符号约 0.3 token/字符）。"""
    if not text:
        return 0
    cjk_count = len(_CJK_RE.findall(text))
    other_count = len(text) - cjk_count
    return max(1, math.ceil(cjk_count * 0.8 + other_count * 0.3))


def _item_get(item: Any, key: str, default: Any = None) -> Any:
    if isinstance(item, dict):
        return item.get(key, default)
    return getattr(item, key, default)


def _extract_content_text(content: Any) -> str:
    """把 SDK history 条目里的 content 字段（字符串或内容块列表）转成可读纯文本。"""
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                text = part.get("text") or part.get("output_text") or part.get("input_text")
                if isinstance(text, str) and text:
                    parts.append(text)
                elif "summary_text" in part and isinstance(part["summary_text"], str):
                    parts.append(part["summary_text"])
            else:
                text = getattr(part, "text", None)
                if isinstance(text, str) and text:
                    parts.append(text)
        return "\n".join(parts)
    return str(content)


def _item_raw_text(item: Any) -> str:
    """提取一条 history 记录用于估算 Token 的核心文本载荷。"""
    item_type = _item_get(item, "type")
    if item_type == "function_call":
        name = _item_get(item, "name", "")
        args = _item_get(item, "arguments", "")
        return f"{name}({args})"
    if item_type == "function_call_output":
        output = _item_get(item, "output", "")
        return output if isinstance(output, str) else json.dumps(output, ensure_ascii=False, default=str)

    content = _item_get(item, "content")
    if content is not None:
        return _extract_content_text(content)
    return json.dumps(item, ensure_ascii=False, default=str)


def estimate_item_tokens(item: Any) -> int:
    """估算单条 history 消息/工具项占用的 Token（含消息结构开销）。"""
    return estimate_text_tokens(_item_raw_text(item)) + 6


def estimate_history_tokens(history: list[Any]) -> int:
    """估算整段短期记忆 history 占用的总 Token 数。"""
    return sum(estimate_item_tokens(item) for item in history)


def _is_summary_anchor(item: Any) -> bool:
    if _item_get(item, "role") != "user":
        return False
    text = _extract_content_text(_item_get(item, "content")).strip()
    return text.startswith(SUMMARY_HEADER)


def _is_summary_ack(item: Any) -> bool:
    if _item_get(item, "role") != "assistant":
        return False
    text = _extract_content_text(_item_get(item, "content")).strip()
    return text == SUMMARY_ACK


def split_history_into_turns(history: list[Any]) -> tuple[str, list[list[Any]]]:
    """把 history 拆分为 (已有压缩摘要, 按用户轮次分组的原子列表)。

    每一轮以 role="user" 为起点，包含该轮全部助理回复、工具调用与工具返回，
    确保后续截取或压缩时绝不会拆散 function_call 与 function_call_output 配对。
    """
    if not history:
        return "", []

    existing_summary = ""
    start_index = 0
    if _is_summary_anchor(history[0]):
        raw = _extract_content_text(_item_get(history[0], "content")).strip()
        existing_summary = raw[len(SUMMARY_HEADER) :].strip()
        start_index = 1
        if len(history) > 1 and _is_summary_ack(history[1]):
            start_index = 2

    turns: list[list[Any]] = []
    for item in history[start_index:]:
        role = _item_get(item, "role")
        if role == "user":
            turns.append([item])
        else:
            if not turns:
                turns.append([item])
            else:
                turns[-1].append(item)

    return existing_summary, turns


def build_summary_anchor(summary: str) -> list[dict[str, str]]:
    """把压缩摘要包装成严格的 user -> assistant 锚点对，兼容所有 Chat Completions 模型。"""
    cleaned = summary.strip()
    return [
        {"role": "user", "content": f"{SUMMARY_HEADER}\n\n{cleaned}"},
        {"role": "assistant", "content": SUMMARY_ACK},
    ]


def analyze_context(
    history: list[Any],
    *,
    max_tokens: int | None = None,
    max_turns: int | None = None,
) -> ContextStats:
    """计算当前短期记忆的轮次、条目数、估算 Token 与工具返回占比。"""
    settings = get_settings()
    effective_max_tokens = max_tokens if max_tokens is not None else settings.context_max_tokens
    effective_max_turns = max_turns if max_turns is not None else settings.context_max_turns

    existing_summary, turns = split_history_into_turns(history)
    tool_output_chars = sum(
        len(_item_raw_text(item))
        for item in history
        if _item_get(item, "type") == "function_call_output"
    )
    return ContextStats(
        turn_count=len(turns),
        item_count=len(history),
        estimated_tokens=estimate_history_tokens(history),
        max_tokens=effective_max_tokens,
        max_turns=effective_max_turns,
        has_summary=bool(existing_summary),
        summary_text=existing_summary,
        tool_output_chars=tool_output_chars,
    )


def format_context_status(history: list[Any]) -> str:
    """渲染 /context 终端面板（零费用、不调模型）。"""
    settings = get_settings()
    stats = analyze_context(history)
    ratio = min(stats.usage_ratio, 1.0)
    filled = round(ratio * 16)
    bar = "#" * filled + "-" * (16 - filled)
    pct = stats.usage_ratio * 100
    auto_label = "开启" if settings.context_auto_compact else "关闭"

    lines = [
        "短期对话上下文状态：",
        f"  估算 Token：[{bar}] {stats.estimated_tokens} / {stats.max_tokens}（{pct:.1f}%）",
        f"  对话轮次  ：{stats.turn_count} / {stats.max_turns} 轮（共 {stats.item_count} 条历史项，工具返回约 {stats.tool_output_chars} 字）",
        f"  自动压缩  ：{auto_label}（触发后完整保留最近 {settings.context_keep_recent_turns} 轮）",
    ]
    if stats.has_summary:
        preview = stats.summary_text.replace("\n", " ")
        if len(preview) > 120:
            preview = preview[:120] + "..."
        lines.append(f"  已有摘要  ：是（{preview}）")
    else:
        lines.append("  已有摘要  ：无（尚未触发压缩）")
    lines.append("  提示：随时可输入 /compact 手动立即压缩早期对话，节省 Token。")
    return "\n".join(lines)


def _truncate_text(text: str, limit: int) -> str:
    cleaned = text.strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit] + f"...（后续省略 {len(cleaned) - limit} 字）"


def _render_turns_for_summary(
    turns: list[list[Any]],
    *,
    max_msg_chars: int = 800,
    max_tool_chars: int = 400,
) -> str:
    """把待压缩的旧轮次整理成紧凑可读文本，防止大段工具返回撑爆摘要请求。"""
    blocks: list[str] = []
    for turn_idx, turn_items in enumerate(turns, start=1):
        lines = [f"--- 第 {turn_idx} 轮 ---"]
        for item in turn_items:
            item_type = _item_get(item, "type")
            role = _item_get(item, "role")
            if role == "user":
                text = _truncate_text(_extract_content_text(_item_get(item, "content")), max_msg_chars)
                if text:
                    lines.append(f"用户：{text}")
            elif role == "assistant":
                text = _truncate_text(_extract_content_text(_item_get(item, "content")), max_msg_chars)
                if text:
                    lines.append(f"助理：{text}")
            elif item_type == "function_call":
                name = _item_get(item, "name", "unknown")
                args = _truncate_text(str(_item_get(item, "arguments", "")), 200)
                lines.append(f"[调用工具] {name}({args})")
            elif item_type == "function_call_output":
                out = _truncate_text(_item_raw_text(item), max_tool_chars)
                lines.append(f"[工具返回] {out}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _fallback_extractive_summary(existing_summary: str, turns: list[list[Any]]) -> str:
    """兜底策略：当摘要模型调用失败时，用确定性规则提取要点，保证压缩流程绝不中断主对话。"""
    lines: list[str] = []
    if existing_summary:
        lines.append("### 已有早期摘要（保留）")
        lines.append(_truncate_text(existing_summary, 400))

    lines.append("### 近期压缩轮次要点（规则兜底提取）")
    for idx, turn_items in enumerate(turns, start=1):
        user_text = ""
        assistant_text = ""
        tools: list[str] = []
        for item in turn_items:
            role = _item_get(item, "role")
            item_type = _item_get(item, "type")
            if role == "user" and not user_text:
                user_text = _truncate_text(_extract_content_text(_item_get(item, "content")), 100)
            elif role == "assistant":
                snippet = _extract_content_text(_item_get(item, "content")).strip()
                if snippet:
                    assistant_text = _truncate_text(snippet, 120)
            elif item_type == "function_call":
                tools.append(str(_item_get(item, "name", "tool")))
        tool_note = f"（调用工具：{', '.join(tools)}）" if tools else ""
        summary_line = f"- 第 {idx} 轮：用户问「{user_text}」{tool_note}"
        if assistant_text:
            summary_line += f" → 助理回复「{assistant_text}」"
        lines.append(summary_line)
    return "\n".join(lines)


async def _summarize_with_llm(existing_summary: str, transcript: str) -> str:
    """调用当前配置的大模型生成结构化滚动摘要。"""
    settings = get_settings()
    user_parts: list[str] = []
    if existing_summary:
        user_parts.append(f"【已有早期摘要】\n{existing_summary}")
    user_parts.append(f"【新增待压缩对话】\n{transcript}")
    user_prompt = "\n\n".join(user_parts)

    async with AsyncOpenAI(
        base_url=settings.llm_base_url,
        api_key=settings.llm_api_key,
        timeout=_SUMMARIZER_TIMEOUT_SECONDS,
    ) as client:
        response = await client.chat.completions.create(
            model=settings.llm_model,
            temperature=0.2,
            max_tokens=900,
            messages=[
                {"role": "system", "content": _COMPACTION_SYSTEM_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
        )

    raw_text = (response.choices[0].message.content or "").strip() if response.choices else ""
    cleaned = _THINK_BLOCK_RE.sub("", raw_text).strip()
    if not cleaned:
        raise ValueError("摘要模型返回空内容")
    return cleaned


async def compact_history(
    history: list[Any],
    *,
    force: bool = False,
    max_tokens: int | None = None,
    max_turns: int | None = None,
    keep_recent_turns: int | None = None,
    summarizer: SummarizerFn | None = None,
) -> CompactionResult:
    """检查并在需要时压缩短期对话历史（支持自动阈值触发与手动 force=True 触发）。"""
    settings = get_settings()
    effective_max_tokens = max_tokens if max_tokens is not None else settings.context_max_tokens
    effective_max_turns = max_turns if max_turns is not None else settings.context_max_turns
    configured_keep = (
        keep_recent_turns if keep_recent_turns is not None else settings.context_keep_recent_turns
    )

    before_tokens = estimate_history_tokens(history)
    existing_summary, turns = split_history_into_turns(history)
    before_turns = len(turns)

    if before_turns <= 1:
        return CompactionResult(
            history=history,
            compacted=False,
            before_tokens=before_tokens,
            after_tokens=before_tokens,
            before_turns=before_turns,
            after_turns=before_turns,
            summary=existing_summary,
            reason="当前对话轮数不足，暂无需压缩",
        )

    token_exceeded = before_tokens >= effective_max_tokens
    turns_exceeded = before_turns > effective_max_turns

    if not force:
        if not settings.context_auto_compact:
            return CompactionResult(
                history=history,
                compacted=False,
                before_tokens=before_tokens,
                after_tokens=before_tokens,
                before_turns=before_turns,
                after_turns=before_turns,
                summary=existing_summary,
                reason="自动压缩已关闭",
            )
        if not token_exceeded and not turns_exceeded:
            return CompactionResult(
                history=history,
                compacted=False,
                before_tokens=before_tokens,
                after_tokens=before_tokens,
                before_turns=before_turns,
                after_turns=before_turns,
                summary=existing_summary,
                reason="未达到上下文压缩阈值",
            )

    # 决定保留最近几轮：
    # - 常规情况保留 configured_keep 轮；
    # - 如果是手动强制压缩或 Token 超限但轮数很少（例如单轮工具返回特别长），自动退让到至少压掉最早的 1 轮。
    if force or token_exceeded:
        effective_keep = max(1, min(configured_keep, before_turns - 1))
    else:
        effective_keep = max(1, configured_keep)

    if before_turns <= effective_keep:
        return CompactionResult(
            history=history,
            compacted=False,
            before_tokens=before_tokens,
            after_tokens=before_tokens,
            before_turns=before_turns,
            after_turns=before_turns,
            summary=existing_summary,
            reason="可压缩的早期轮次不足",
        )

    older_turns = turns[:-effective_keep]
    recent_turns = turns[-effective_keep:]
    transcript = _render_turns_for_summary(older_turns)

    summarize_fn = summarizer or _summarize_with_llm
    used_fallback = False
    try:
        new_summary = (await summarize_fn(existing_summary, transcript)).strip()
        if not new_summary:
            raise ValueError("摘要结果为空")
    except Exception:
        new_summary = _fallback_extractive_summary(existing_summary, older_turns)
        used_fallback = True

    compacted_history: list[Any] = [
        *build_summary_anchor(new_summary),
        *[item for turn in recent_turns for item in turn],
    ]
    after_tokens = estimate_history_tokens(compacted_history)

    # 非强制且仅因 Token 触发时，如果摘要反而比原文更长就不替换，避免负优化
    if not force and not turns_exceeded and after_tokens >= before_tokens:
        return CompactionResult(
            history=history,
            compacted=False,
            before_tokens=before_tokens,
            after_tokens=before_tokens,
            before_turns=before_turns,
            after_turns=before_turns,
            summary=existing_summary,
            reason="压缩后未节省 Token，保留原始上下文",
        )

    trigger_reason = (
        "手动触发"
        if force
        else ("估算 Token 超过阈值" if token_exceeded else "对话轮数超过阈值")
    )
    return CompactionResult(
        history=compacted_history,
        compacted=True,
        before_tokens=before_tokens,
        after_tokens=after_tokens,
        before_turns=before_turns,
        after_turns=len(recent_turns),
        compacted_turns=len(older_turns),
        summary=new_summary,
        used_fallback=used_fallback,
        reason=trigger_reason,
    )
