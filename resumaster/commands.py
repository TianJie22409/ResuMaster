"""斜杠命令表与终端候选菜单补全器（基于 prompt_toolkit）。

工作机制（为什么打 "/" 就能自动弹出联想菜单）：
1. 主循环使用异步的 `await session.prompt_async(...)`（切忌在 async 函数里调用同步 `session.prompt`，
   否则会触发 `RuntimeError: asyncio.run() cannot be called from a running event loop` 并回退到原生 input）；
2. `PromptSession` 开启 `complete_while_typing=True` + `CompleteStyle.COLUMN` 单列菜单，
   每敲一个字符都会实时调用 `SlashCommandCompleter.get_completions()`；
3. 补全器不仅匹配内置静态命令表，还会实时读取 `skills/` 目录动态补全 `/skills <技能名>`；
   优先按前缀匹配，没有前缀命中时回退到关键词子串匹配（例如输 `/force` 也能联想到 `/kb import --force`）。
"""

from collections.abc import Iterator

from prompt_toolkit.completion import CompleteEvent, Completer, Completion
from prompt_toolkit.document import Document

from resumaster.skills import discover_skills

# (命令, 中文说明)：顺序即候选菜单的展示顺序
COMMANDS: list[tuple[str, str]] = [
    ("/team", "查看团队分工、本地工具与交接关系"),
    ("/mcp", "查看外部 MCP 连接与自动发现的工具"),
    ("/memory", "查看长期记忆档案"),
    ("/memory clear", "清空全部长期记忆（需二次确认）"),
    ("/memory off", "关闭长期记忆自动注入"),
    ("/memory on", "恢复长期记忆自动注入"),
    ("/kb", "查看个人知识库状态"),
    ("/kb import", "导入 data/knowledge 与 data/notes 下的文档"),
    ("/kb import --force", "强制重新切块并重算向量"),
    ("/plan", "查看任务计划进度板"),
    ("/skills", "查看已安装的按需加载技能模块目录"),
    ("/context", "查看短期对话轮数与估算 Token 占用"),
    ("/compact", "手动把早期对话压缩为结构化摘要"),
    ("/home", "切回 ResuMaster总控主管"),
    ("/clear", "清空本次对话的短期记忆"),
    ("/exit", "退出程序"),
]


def _builtin_command_names() -> set[str]:
    return {cmd.lower() for cmd, _ in COMMANDS}


def _all_candidates() -> list[tuple[str, str]]:
    """合并静态命令表、动态 `/<技能名>` 快捷执行命令与 `/skills <技能名>` 预览命令。"""
    candidates = list(COMMANDS)
    builtin = _builtin_command_names()
    skills = discover_skills()
    # 动态技能快捷命令：输入 "/" 时直接联想出来，选中后可带需求或直接回车触发
    for skill in skills:
        slash_cmd = f"/{skill.name}"
        if slash_cmd.lower() not in builtin:
            candidates.append((slash_cmd, f"[技能] {skill.description}"))
    for skill in skills:
        candidates.append((f"/skills {skill.name}", f"预览技能规范：{skill.description}"))
    return candidates


class SlashCommandCompleter(Completer):
    """输入以 "/" 开头时实时给出候选菜单（支持带空格的子命令、动态技能名与子串模糊兜底）。"""

    def get_completions(
        self, document: Document, complete_event: CompleteEvent
    ) -> Iterator[Completion]:
        text = document.text_before_cursor
        if not text.startswith("/"):
            return

        typed = text.lower()
        candidates = _all_candidates()

        # 1. 优先精确前缀匹配（输入 "/" 时列出全部内置命令；输入 "/skills " 时列出所有技能预览）
        prefix_matches = [
            (cmd, desc)
            for cmd, desc in candidates
            if cmd.lower().startswith(typed)
            and (typed.startswith("/skills ") or not cmd.lower().startswith("/skills "))
        ]
        # 如果用户输入了 "/skills"，也把动态子命令紧跟在后面方便继续选
        if typed == "/skills":
            prefix_matches.extend(
                (cmd, desc)
                for cmd, desc in candidates
                if cmd.lower().startswith("/skills ")
            )

        if prefix_matches:
            for command, description in prefix_matches:
                yield Completion(
                    command,
                    start_position=-len(text),
                    display=command,
                    display_meta=description,
                )
            return

        # 2. 前缀无命中且已输入关键词（如 "/force"、"/on"）时，按子串模糊兜底
        keyword = typed.lstrip("/").strip()
        if len(keyword) >= 2:
            for command, description in candidates:
                if keyword in command.lower() or keyword in description.lower():
                    yield Completion(
                        command,
                        start_position=-len(text),
                        display=command,
                        display_meta=description,
                    )
