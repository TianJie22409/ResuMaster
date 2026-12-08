"""MCP 配置加载层（极薄胶水，底层连接全部复用 OpenAI Agents SDK）。

职责：
1. 读取 mcp_servers.json，用 config.py / 环境变量替换 ${VAR} 占位符（密钥绝不进 JSON）；
2. 根据 transport 自动实例化 SDK 原生的 MCPServerStdio（本地）或 MCPServerStreamableHttp（远程）；
3. 自动处理 Windows 下 npx -> npx.cmd 兼容，避免 PowerShell 脚本策略报错；
4. 把外部高风险写/发工具接到第 6 关的人机协同审批策略上；
5. 如果某个 MCP 尚未填好密钥，优雅跳过并给出清晰提示，绝不拖垮整个系统启动。
"""

import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Literal

from agents.mcp import (
    MCPServer,
    MCPServerManager,
    MCPServerStdio,
    MCPServerStreamableHttp,
)
from pydantic import BaseModel, Field

from resumaster.config import get_settings
from resumaster.hitl import is_risky_mcp_tool_name, require_approval_for_mcp_tool

_PLACEHOLDER_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


class MCPServerEntry(BaseModel):
    """mcp_servers.json 中的单条 MCP 服务配置。"""

    name: str
    enabled: bool = True
    transport: Literal["stdio", "streamable_http"]
    # stdio 专属字段
    command: str = ""
    args: list[str] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)
    # streamable_http 专属字段
    url: str = ""
    headers: dict[str, str] = Field(default_factory=dict)
    # 通用字段
    approval: Literal["risky_writes", "always", "never"] = "risky_writes"
    timeout_seconds: float = 30.0
    description: str = ""


class MCPConfigFile(BaseModel):
    """mcp_servers.json 顶层结构。"""

    servers: list[MCPServerEntry] = Field(default_factory=list)


def _lookup_var(var_name: str) -> str:
    """依次从 config.py Settings 和进程环境变量读取变量值。"""
    settings = get_settings()
    attr_name = var_name.lower()
    if hasattr(settings, attr_name):
        value = getattr(settings, attr_name)
        if value is not None and str(value).strip():
            return str(value).strip()
    return os.getenv(var_name, "").strip()


def _resolve_placeholders(text: str, missing: list[str]) -> str:
    """把字符串中的 ${VAR} 替换为真实配置值；若变量为空则记录到 missing 列表。"""

    def _replace(match: re.Match[str]) -> str:
        var_name = match.group(1)
        val = _lookup_var(var_name)
        if not val:
            if var_name not in missing:
                missing.append(var_name)
            return ""
        return val

    return _PLACEHOLDER_RE.sub(_replace, text)


def _normalize_windows_command(command: str) -> str:
    """Windows 下自动优先解析为 .cmd / .exe，避免 npx / lark-mcp 撞到 .ps1 执行策略报错。"""
    if sys.platform != "win32":
        return command
    if Path(command).suffix:
        return command
    for candidate in (f"{command}.cmd", f"{command}.exe", command):
        resolved = shutil.which(candidate)
        if resolved and not resolved.lower().endswith(".ps1"):
            return resolved
    return command


def _summarize_error(err: Any) -> str:
    """把 Python 3.11+ 嵌套的 ExceptionGroup 展开成最内层的真实报错原因。"""
    if isinstance(err, BaseExceptionGroup) and err.exceptions:
        return _summarize_error(err.exceptions[0])
    return str(err)


def _build_approval_setting(policy: Literal["risky_writes", "always", "never"]) -> Any:
    if policy == "risky_writes":
        return require_approval_for_mcp_tool
    return policy


def build_mcp_servers(config_path: Path | None = None) -> tuple[list[MCPServer], list[str]]:
    """根据 mcp_servers.json 构造待连接的 SDK MCPServer 实例列表。

    返回:
        (servers, skipped_notices)
        - servers: 已就绪、可直接交给 MCPServerManager 连接的 MCPServer 列表
        - skipped_notices: 被跳过或未填密钥的友好说明（供启动提示和 /mcp 指令展示）
    """
    path = config_path or get_settings().mcp_config_file
    if not path.exists():
        return [], [f"未找到 MCP 配置文件：{path}"]

    raw = json.loads(path.read_text(encoding="utf-8"))
    parsed = MCPConfigFile.model_validate(raw)

    servers: list[MCPServer] = []
    skipped_notices: list[str] = []

    for entry in parsed.servers:
        if not entry.enabled:
            skipped_notices.append(f"{entry.name} ({entry.transport})：当前未启用（enabled=false）")
            continue

        missing: list[str] = []
        approval_setting = _build_approval_setting(entry.approval)

        if entry.transport == "stdio":
            command = _resolve_placeholders(entry.command, missing)
            args = [_resolve_placeholders(arg, missing) for arg in entry.args]
            env = {k: _resolve_placeholders(v, missing) for k, v in entry.env.items()}
            if missing:
                skipped_notices.append(
                    f"{entry.name} (stdio)：缺少配置 {', '.join(missing)}，已跳过（填进 ResuMaster/.env 重启即连）"
                )
                continue
            if not command:
                skipped_notices.append(f"{entry.name} (stdio)：command 为空，已跳过")
                continue

            params: dict[str, Any] = {
                "command": _normalize_windows_command(command),
                "args": args,
            }
            if env:
                params["env"] = env

            servers.append(
                MCPServerStdio(
                    params=params,  # type: ignore[arg-type]
                    name=entry.name,
                    cache_tools_list=True,
                    client_session_timeout_seconds=entry.timeout_seconds,
                    require_approval=approval_setting,
                )
            )

        elif entry.transport == "streamable_http":
            url = _resolve_placeholders(entry.url, missing)
            headers = {k: _resolve_placeholders(v, missing) for k, v in entry.headers.items()}
            if missing:
                skipped_notices.append(
                    f"{entry.name} (streamable_http)：缺少配置 {', '.join(missing)}，已跳过"
                )
                continue
            if not url:
                skipped_notices.append(f"{entry.name} (streamable_http)：url 为空，已跳过")
                continue

            http_params: dict[str, Any] = {
                "url": url,
                "timeout": entry.timeout_seconds,
            }
            if headers:
                http_params["headers"] = headers

            servers.append(
                MCPServerStreamableHttp(
                    params=http_params,  # type: ignore[arg-type]
                    name=entry.name,
                    cache_tools_list=True,
                    client_session_timeout_seconds=entry.timeout_seconds,
                    require_approval=approval_setting,
                )
            )

    return servers, skipped_notices


def _transport_label(server: MCPServer) -> str:
    if isinstance(server, MCPServerStdio):
        return "stdio"
    if isinstance(server, MCPServerStreamableHttp):
        return "streamable_http"
    return type(server).__name__


async def format_mcp_status(
    manager: MCPServerManager,
    skipped_notices: list[str],
) -> str:
    """渲染 /mcp 终端状态面板：展示已连接服务、传输协议、自动发现的工具及审批标记。"""
    lines = ["外部 MCP 连接状态："]

    if manager.active_servers:
        for server in manager.active_servers:
            transport = _transport_label(server)
            try:
                tools = await server.list_tools()
                lines.append(f"  [已连接] {server.name}（协议：{transport} | 发现工具：{len(tools)} 个）")
                for tool in tools:
                    risk_tag = " [需审批]" if is_risky_mcp_tool_name(tool.name, tool.annotations) else ""
                    desc = (tool.description or "").strip().splitlines()[0] if tool.description else ""
                    if len(desc) > 56:
                        desc = desc[:56] + "..."
                    lines.append(f"      - {tool.name}{risk_tag}" + (f" — {desc}" if desc else ""))
            except Exception as error:
                lines.append(f"  [已连接] {server.name}（协议：{transport} | 拉取工具列表失败：{error}）")
    else:
        lines.append("  （当前没有活跃的外部 MCP 连接）")

    if manager.failed_servers:
        lines.append("连接失败的服务：")
        for server in manager.failed_servers:
            err = _summarize_error(manager.errors.get(server, "未知错误"))
            lines.append(f"  [失败] {server.name}：{err}")

    if skipped_notices:
        lines.append("未启用 / 待配置的服务：")
        for notice in skipped_notices:
            lines.append(f"  [跳过] {notice}")

    return "\n".join(lines)
