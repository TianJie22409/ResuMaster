"""ResuMaster 命令行启动入口（流式输出 + 多智能体团队 + 长期记忆 + 人机协同 + MCP + RAG + 上下文压缩 + Skills）。

运行方式（在 ResuMaster 目录下）：
    uv run python main.py
"""

import asyncio
from pathlib import Path
from typing import Any

from agents.items import ToolApprovalItem
from agents.mcp import MCPServerManager
from prompt_toolkit import PromptSession
from prompt_toolkit.history import InMemoryHistory
from prompt_toolkit.shortcuts import CompleteStyle
from pydantic import ValidationError

from resumaster.agents import create_team
from resumaster.commands import SlashCommandCompleter
from resumaster.config import get_settings
from resumaster.context import compact_history, format_context_status
from resumaster.hitl import ApprovalDecision, format_approval_card
from resumaster.knowledge import format_knowledge_status, ingest_document, list_documents
from resumaster.knowledge.chunking import SUPPORTED_SUFFIXES, knowledge_dir, sandbox_root
from resumaster.mcp_client import build_mcp_servers, format_mcp_status
from resumaster.memory import (
    clear_memories,
    format_memories,
    query_memories,
    set_memory_injection,
)
from resumaster.planning import format_plan, get_latest_plan
from resumaster.runner import stream_turn
from resumaster.skills import discover_skills, format_skills_catalog, get_skill

# 主管用 as_tool 委派给专员的工具名，打印时单独标成 [委派专员] 更直观
_DELEGATE_TOOLS = {"ask_planner", "ask_executor", "ask_feishu"}

# prompt_toolkit 读取失败时只提示一次，避免每轮对话都刷屏
_FALLBACK_NOTICED = False


def _create_prompt_session() -> PromptSession | None:
    """创建带斜杠命令候选菜单的异步输入会话；非交互终端（如管道重定向）时返回 None 回退到原生 input。"""
    try:
        return PromptSession(
            completer=SlashCommandCompleter(),
            history=InMemoryHistory(),
            complete_while_typing=True,
            complete_style=CompleteStyle.COLUMN,
            reserve_space_for_menu=8,
        )
    except Exception as error:
        print(
            f"[提示] 交互式输入不可用（{type(error).__name__}: {error}），"
            "已回退到原生 input，斜杠命令联想不会生效。"
        )
        return None


async def _read_user_input(session: PromptSession | None, message: str) -> str:
    """优先用 prompt_toolkit 的异步接口读取输入（避免与 asyncio 事件循环冲突导致菜单失效）。"""
    global _FALLBACK_NOTICED
    if session is not None:
        try:
            # 先单独换行，再把单行提示词交给 prompt_toolkit，避免 Windows 终端弹出下拉菜单时光标错位
            print()
            return await session.prompt_async(message)
        except (EOFError, KeyboardInterrupt):
            raise
        except Exception as error:
            if not _FALLBACK_NOTICED:
                _FALLBACK_NOTICED = True
                print(
                    f"[提示] 交互式输入异常（{type(error).__name__}: {error}），"
                    "已回退到原生 input，斜杠命令联想不会生效。"
                )
    return input(f"\n{message}")


def _print_team(team: dict[str, Any]) -> None:
    print(f"当前数字员工团队（{len(team)} 人编制）：")
    for member in team.values():
        tool_names = [tool.name for tool in member.tools]
        mcp_names = [server.name for server in getattr(member, "mcp_servers", [])]
        handoff_names = [
            getattr(h, "agent_name", getattr(h, "name", str(h))) for h in member.handoffs
        ]
        print(f"  - {member.name}")
        print(f"      本地工具：{', '.join(tool_names) if tool_names else '无'}")
        if mcp_names:
            print(f"      外部 MCP：{', '.join(mcp_names)}（输入 /mcp 查看自动发现的工具）")
        if handoff_names:
            print(f"      可交接给：{', '.join(handoff_names)}")


def _import_all_documents(*, force: bool = False) -> None:
    """把 data/knowledge/（含子目录）与 data/notes/ 下的文档批量导入知识库（全程不消耗对话 token）。"""
    root = sandbox_root()
    candidates: list[Path] = []
    for folder in (knowledge_dir(), root / "notes"):
        if not folder.exists():
            continue
        matched = [
            path
            for path in folder.rglob("*")
            if path.is_file() and path.suffix.lower() in SUPPORTED_SUFFIXES
        ]
        candidates.extend(sorted(matched))

    if not candidates:
        print(f"在 {knowledge_dir()} 和 data/notes/ 下没有找到可导入的文档。")
        return

    mode_hint = "（强制重切并重算向量）" if force else "（首次导入需要向量化，请稍候）"
    print(f"正在导入 {len(candidates)} 份文档{mode_hint}...", flush=True)
    for path in candidates:
        try:
            outcome = ingest_document(str(path), force=force)
            doc = outcome.document
            flag = {"imported": "新增", "updated": "更新", "unchanged": "跳过"}[outcome.status]
            vector = "已向量化" if outcome.vectorized else "仅关键词"
            print(f"  [{flag}] {doc.title}（{doc.chunk_count} 块 | {vector}）", flush=True)
            if outcome.note:
                print(f"        {outcome.note}", flush=True)
        except Exception as error:
            print(f"  [失败] {path.name}：{error}", flush=True)


async def _cli_approval_handler(interruption: ToolApprovalItem) -> ApprovalDecision:
    """终端人工审批处理器：支持同意、始终放行、拒绝，或直接输入修改意见纠偏。"""
    print(format_approval_card(interruption), flush=True)
    prompt = "请审批（y=同意 / a=本次始终放行 / n=拒绝 / 或直接输入修改意见）: "
    try:
        choice = input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        return ApprovalDecision(approved=False, reason="用户取消了审批输入，拒绝执行该操作。")

    lower = choice.lower()
    if lower in {"y", "yes", "同意", "批准"}:
        return ApprovalDecision(approved=True)
    if lower in {"a", "always", "始终放行"}:
        return ApprovalDecision(approved=True, always_approve=True)
    if lower in {"", "n", "no", "拒绝", "取消"}:
        return ApprovalDecision(approved=False, reason="用户明确拒绝执行该高风险操作。")
    return ApprovalDecision(
        approved=False,
        reason=f"用户拒绝了原操作，并给出新的修改指示：{choice}",
    )


async def chat_loop() -> None:
    """终端多轮流式对话主循环（自动管理外部 MCP 的连接与退出清理）。"""
    settings = get_settings()
    configured_servers, skipped_notices = build_mcp_servers()

    if configured_servers:
        names = ", ".join(server.name for server in configured_servers)
        print(f"正在连接外部 MCP 服务：{names}（首次拉取可能需要 10~20 秒）...", flush=True)

    # MCPServerManager 会在进入 with 块时统一握手连接，退出时自动关闭子进程/HTTP 连接，绝不留僵尸进程
    async with MCPServerManager(
        configured_servers,
        connect_timeout_seconds=45.0,
        cleanup_timeout_seconds=10.0,
        drop_failed_servers=True,
    ) as mcp_manager:
        active_mcp = list(mcp_manager.active_servers)
        coordinator, team = create_team(mcp_servers=active_mcp)
        current_agent = coordinator

        mem_count = len(query_memories(limit=100))
        kb_count = len(list_documents())
        skill_count = len(discover_skills())
        print("=" * 78)
        print(
            f"  ResuMaster 数字员工团队已就绪（模型：{settings.llm_model} | 团队：{len(team)}人 | "
            f"记忆：{mem_count}条 | 知识库：{kb_count}份 | 技能：{skill_count}个 | MCP：{len(active_mcp)}个）"
        )
        print("  指令：/team 团队 | /mcp 连接 | /memory 记忆 | /kb 知识库 | /skills 技能 | /plan 看板 | /context | /compact | /home | /clear | exit")
        print("  提示：输入 / 会自动弹出命令候选，方向键选择、Tab 或回车补全")
        print("=" * 78)

        if mcp_manager.failed_servers:
            for failed in mcp_manager.failed_servers:
                print(f"  [MCP 连接失败] {failed.name}：{mcp_manager.errors.get(failed)}")
        elif not active_mcp and skipped_notices:
            print("  [提示] 飞书 MCP 尚未配置凭证，已自动跳过（输入 /mcp 查看说明，不影响本地功能）")

        history: list[Any] = []
        session = _create_prompt_session()

        while True:
            try:
                user_input = (
                    await _read_user_input(
                        session, f"你（当前接待：{current_agent.name}）: "
                    )
                ).strip()
            except (EOFError, KeyboardInterrupt):
                print("\n再见！祝学习顺利。")
                break

            if not user_input:
                continue
            if user_input.lower() in {"exit", "quit", "退出", "/exit"}:
                print("再见！祝学习顺利。")
                break
            if user_input.lower() == "/clear":
                history.clear()
                current_agent = coordinator
                print("已清空本次对话的短期记忆，并切回 ResuMaster总控主管（你的长期记忆档案依然保留，输入 /memory 查看）。")
                continue
            if user_input.lower() == "/home":
                current_agent = coordinator
                print("已切回 ResuMaster总控主管 接待。")
                continue
            if user_input.lower() == "/team":
                _print_team(team)
                continue
            if user_input.lower() == "/mcp":
                print(await format_mcp_status(mcp_manager, skipped_notices))
                continue
            if user_input.lower() == "/memory":
                print(format_memories(query_memories(limit=50)))
                continue
            if user_input.lower() == "/memory clear":
                count = len(query_memories(limit=1000))
                if not count:
                    print("长期记忆库已经是空的。")
                    continue
                try:
                    confirm = input(
                        f"确认清空全部 {count} 条长期记忆？不可恢复（y=确认 / 其他=取消）: "
                    ).strip().lower()
                except (EOFError, KeyboardInterrupt):
                    print("\n已取消，长期记忆保持不变。")
                    continue
                if confirm in {"y", "yes", "确认"}:
                    print(f"已清空 {clear_memories()} 条长期记忆。")
                else:
                    print("已取消，长期记忆保持不变。")
                continue
            if user_input.lower() in {"/memory off", "/memory on"}:
                enable = user_input.lower().endswith("on")
                set_memory_injection(enable)
                if enable:
                    print("已恢复长期记忆自动注入。")
                else:
                    print("已关闭长期记忆自动注入（记忆仍存库，输入 /memory 查看；重启程序后恢复默认开启）。")
                continue
            if user_input.lower() == "/kb":
                print(format_knowledge_status())
                continue
            if user_input.lower() == "/kb import":
                _import_all_documents(force=False)
                continue
            if user_input.lower() in {"/kb import --force", "/kb import -f"}:
                _import_all_documents(force=True)
                continue
            if user_input.lower() == "/plan":
                plan = get_latest_plan()
                if plan is None:
                    print("当前还没有任务计划。试试说“帮我制定3天面试准备计划”。")
                else:
                    print(format_plan(plan))
                continue
            if user_input.lower() == "/skills":
                print(format_skills_catalog(discover_skills()))
                continue
            if user_input.lower().startswith("/skills "):
                skill_name = user_input[len("/skills ") :].strip()
                doc = get_skill(skill_name)
                if doc is None:
                    print(f"未找到技能 '{skill_name}'，输入 /skills 查看全部可用技能。")
                else:
                    print(f"=== 技能详情：{doc.meta.name}（{doc.meta.source_path}）===\n{doc.body}")
                continue
            if user_input.startswith("/"):
                # 支持 `/resume-star ...`、`/jd-analysis ...`、`/mock-interview-rubric` 等动态技能斜杠快捷触发
                head, _, remainder = user_input[1:].partition(" ")
                matched_skill = get_skill(head) if head else None
                if matched_skill is not None:
                    extra = remainder.strip()
                    print(
                        f"  [快捷触发技能] /{matched_skill.meta.name}"
                        + (f"（任务：{extra[:60]}）" if extra else "（基于当前上下文）"),
                        flush=True,
                    )
                    if extra:
                        user_input = (
                            f"请先调用 load_skill(\"{matched_skill.meta.name}\") 加载完整技能规范，"
                            f"然后严格按照该规范完成以下任务：\n{extra}"
                        )
                    else:
                        user_input = (
                            f"请先调用 load_skill(\"{matched_skill.meta.name}\") 加载完整技能规范，"
                            f"然后严格按照该规范处理我们当前对话里的内容；如果当前还没有足够原文或材料，请简要告诉我需要提供什么。"
                        )
                else:
                    print(f"未知指令：{user_input}（输入 / 可查看全部可用指令与技能）。")
                    continue
            if user_input.lower() == "/context":
                print(format_context_status(history))
                continue
            if user_input.lower() == "/compact":
                print("正在压缩早期对话上下文，请稍候...", flush=True)
                result = await compact_history(history, force=True, keep_recent_turns=2)
                if not result.compacted:
                    print(f"未执行压缩：{result.reason}。")
                else:
                    history = result.history
                    saved = max(0, result.before_tokens - result.after_tokens)
                    ratio = (saved / result.before_tokens * 100) if result.before_tokens else 0.0
                    mode_note = "（规则兜底摘要）" if result.used_fallback else ""
                    print(
                        f"已完成上下文压缩{mode_note}：压缩早期 {result.compacted_turns} 轮，"
                        f"保留最近 {result.after_turns} 轮；"
                        f"估算 Token {result.before_tokens} -> {result.after_tokens}（节省 {ratio:.1f}%）。"
                    )
                    print("\n最新摘要：\n" + result.summary)
                continue

            turn_input = history + [{"role": "user", "content": user_input}]
            printing_text = False

            async for event in stream_turn(
                current_agent,
                turn_input,
                max_turns=15,
                approval_handler=_cli_approval_handler,
            ):
                if event.kind == "context_compacted":
                    before_t = event.data["before_tokens"]
                    after_t = event.data["after_tokens"]
                    saved_pct = ((before_t - after_t) / before_t * 100) if before_t else 0.0
                    fallback_note = "（规则兜底）" if event.data.get("used_fallback") else ""
                    print(
                        f"  [上下文压缩{fallback_note}] {event.data['reason']}，已压缩早期 "
                        f"{event.data['compacted_turns']} 轮并保留最近 {event.data['after_turns']} 轮"
                        f"（估算 Token：{before_t} -> {after_t}，节省 {saved_pct:.1f}%）",
                        flush=True,
                    )

                elif event.kind == "tool_call":
                    if printing_text:
                        print()
                        printing_text = False
                    name = event.data["name"]
                    args = event.data["arguments"]
                    tag = "委派专员" if name in _DELEGATE_TOOLS else "工具调用"
                    preview_args = args if len(args) <= 140 else args[:140] + "..."
                    print(f"  [{tag}] {name}({preview_args})", flush=True)

                elif event.kind == "tool_output":
                    preview = event.data["output"].replace("\n", " ")
                    if len(preview) > 140:
                        preview = preview[:140] + "..."
                    print(f"  [执行回传] {preview}", flush=True)

                elif event.kind == "agent_change":
                    if printing_text:
                        print()
                        printing_text = False
                    print(
                        f"  [团队交接] {event.data['from_agent']} -> {event.data['to_agent']}",
                        flush=True,
                    )

                elif event.kind == "approval_required":
                    if printing_text:
                        print()
                        printing_text = False

                elif event.kind == "approval_resolved":
                    if event.data["approved"]:
                        suffix = "（本次对话始终放行）" if event.data.get("always_approve") else ""
                        print(f"  [审批通过] 已放行 {event.data['tool_name']}{suffix}，恢复执行...", flush=True)
                    else:
                        print(
                            f"  [审批拒绝] 已拦截 {event.data['tool_name']}（{event.data['reason']}）",
                            flush=True,
                        )

                elif event.kind == "text_delta":
                    if not printing_text:
                        print(f"\n{event.data['agent_name']}: ", end="", flush=True)
                        printing_text = True
                    print(event.data["delta"], end="", flush=True)

                elif event.kind == "done":
                    if printing_text:
                        print()
                    current_agent = event.data["last_agent"]
                    history = event.data["history"]


def main() -> None:
    try:
        get_settings()
    except ValidationError as error:
        missing = ", ".join(str(item["loc"][0]).upper() for item in error.errors())
        print(f"缺少必要配置：{missing}。请参考 .env.example 在项目根目录创建 .env 文件并填写配置（或设置 AGENT_ENV_FILE）。")
        raise SystemExit(1) from error

    asyncio.run(chat_loop())


if __name__ == "__main__":
    main()
