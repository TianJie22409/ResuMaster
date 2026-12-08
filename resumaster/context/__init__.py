"""第 10 关：短期对话上下文压缩（Context Compaction）。"""

from resumaster.context.compactor import (
    SUMMARY_ACK,
    SUMMARY_HEADER,
    CompactionResult,
    ContextStats,
    analyze_context,
    build_summary_anchor,
    compact_history,
    estimate_history_tokens,
    estimate_text_tokens,
    format_context_status,
    split_history_into_turns,
)

__all__ = [
    "SUMMARY_ACK",
    "SUMMARY_HEADER",
    "CompactionResult",
    "ContextStats",
    "analyze_context",
    "build_summary_anchor",
    "compact_history",
    "estimate_history_tokens",
    "estimate_text_tokens",
    "format_context_status",
    "split_history_into_turns",
]
