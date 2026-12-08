"""团队与外部 MCP 的装配：服务启动时连上 MCP、造好团队；关闭时干净收尾。

为什么单独一个文件？因为"连 MCP + 建团队"是**开机动作**，不是每个请求都要做的。
main.py 的 lifespan 里只需要写一行 `async with team_lifespan(app):`。

注意：这里只调用内核暴露的接口（build_mcp_servers / create_team），内核一行不改。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from agents import Agent
from agents.mcp import MCPServerManager
from fastapi import FastAPI

from resumaster.agents import create_team
from resumaster.mcp_client import build_mcp_servers


@asynccontextmanager
async def team_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """开门：连 MCP + 建团队；关门：自动关掉所有 MCP。

    用法（见 app/main.py）：
        async with team_lifespan(app):
            yield      # 服务运行期间 MCP 一直保持连接
    """
    # 从 mcp_servers.json 读配置并实例化；没配密钥的会被跳过并记进 skipped_notices
    configured_servers, skipped_notices = build_mcp_servers()

    # MCPServerManager 是 SDK 提供的"总管"：进入 with 时统一握手连接，
    # 退出 with 时统一关闭（stdio 子进程 / HTTP 连接），所以不会留下僵尸进程。
    async with MCPServerManager(
        configured_servers,
        connect_timeout_seconds=45.0,
        cleanup_timeout_seconds=10.0,
        drop_failed_servers=True,  # 某个 MCP 连不上就跳过它，绝不拖垮整个服务
    ) as mcp_manager:
        # 用"真正连上的" MCP 服务器去装配团队（连上了才有第 5 人「飞书协同专员」）
        coordinator, team = create_team(mcp_servers=list(mcp_manager.active_servers))

        # 挂到 app.state 上：后面每个请求都能通过 request.app.state 拿到
        app.state.coordinator = coordinator
        app.state.team = team
        app.state.mcp_manager = mcp_manager
        app.state.skipped_notices = skipped_notices

        yield  # ← 分界线：服务运行期间 MCP 一直连着

    # ← 走出 with：SDK 自动清理所有 MCP 连接


def build_team(
    app: FastAPI,
    *,
    model: Any | None = None,
    model_settings: Any | None = None,
) -> dict[str, Agent]:
    """按"指定模型"重新装配一支团队（给 Web 外壳的"自定义模型"用）。

    开机时建好的那支队伍用的是配置中心的默认模型；用户在界面上配了自己的模型后，
    每次发消息就按他的配置现装配一支（装配只是造几个 Agent 对象，不联网、很快）。
    MCP 连接是开机时连好的，这里直接复用，不会重复拉起子进程。
    """
    manager = getattr(app.state, "mcp_manager", None)
    servers = list(manager.active_servers) if manager is not None else []
    _, team = create_team(mcp_servers=servers, model=model, model_settings=model_settings)
    return team


def find_agent(team: dict[str, Agent], name: str | None) -> Agent:
    """按 Agent 的 name 从团队里把人找回来；找不到（或从没存过）就回总控主管。

    为什么需要它：内核的"交接"是跨轮生效的——上一轮面试导师在接待你，
    这一轮就得继续由他接待。所以我们把名字存进 conversations.last_agent，
    下一轮用它把 Agent 实例找回来。
    """
    if name:
        for agent in team.values():
            if agent.name == name:
                return agent
    return team["coordinator"]
