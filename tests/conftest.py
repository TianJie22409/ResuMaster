"""测试环境隔离：临时数据库 + 临时数据目录 + 不连 MCP + 假模型。

**必须在导入任何 app 代码之前设置环境变量**，因为数据库引擎在导入时就绑定了库文件。
这样测试永远碰不到你的真实 data/ 和 web.sqlite。

零 token：把 app.services.chats.stream_turn 换成假函数，根本不联网调模型。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import threading
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

# ---------------- 环境隔离（必须在 import app 之前） ----------------
_TMP = Path(tempfile.mkdtemp(prefix="resumaster_shell_test_"))

os.environ["AGENT_ENV_FILE"] = ""  # 测试不读取任何外部共享密钥文件
os.environ["DB_URL"] = f"sqlite:///{(_TMP / 'test.db').as_posix()}"  # 临时数据库
os.environ["DATA_DIR"] = (_TMP / "data").as_posix()  # 内核的待办/笔记/记忆/知识库都写这里
os.environ["MCP_CONFIG_FILE"] = (_TMP / "mcp_servers.json").as_posix()  # 不连飞书 MCP
os.environ["LLM_API_KEY"] = "test-key"  # 建团队要个 Key 占位，但不会真用
os.environ["SESSION_SECRET"] = "test-secret"
os.environ["APPROVAL_TIMEOUT"] = "30"

# 关掉向量化与重排：测试不调用任何外部服务
os.environ["EMBEDDING_API_KEY"] = ""
os.environ["SILICONFLOW_API_KEY"] = ""
os.environ["EMBEDDING_BASE_URL"] = ""
os.environ["SILICONFLOW_BASE_URL"] = ""
os.environ["FEISHU_APP_ID"] = ""
os.environ["FEISHU_APP_SECRET"] = ""

# 一份"没有任何 MCP 服务"的配置
(_TMP / "mcp_servers.json").write_text(json.dumps({"servers": []}), encoding="utf-8")

# ---------------- 现在才能导入 app ----------------
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import app.services.chats as chat_service  # noqa: E402
from app.main import app  # noqa: E402
from resumaster.runner import StreamEvent  # noqa: E402


class FakeAgent:
    """假的 Agent：外壳只需要读它的 .name。"""

    def __init__(self, name: str) -> None:
        self.name = name


class FakeTurn:
    """一次假的 stream_turn：按脚本吐事件，支持"审批暂停"和"卡住不结束"。

    用法（见 test_shell.py）：
        fake_turn.events = [StreamEvent("text_delta", {...}), ...]
        fake_turn.history = [{"role": "assistant", "content": "你好"}]
    """

    def __init__(self) -> None:
        self.events: list[StreamEvent] = []
        # 这一轮"新产生"的历史条目，会被拼到 turn_input 后面作为 done 事件的 history
        self.history: list[dict] = []
        self.last_agent_name = "ResuMaster总控主管"
        self.final_output = "假模型的最终回答"
        # 审批：内核是"先给事件、再调 handler 并等结果"，这里照做
        self.handler_decision = None
        # 防重入测试用：hold=True 时这一轮会卡住，直到 release 被 set
        self.hold = False
        self.started = threading.Event()
        self.release = threading.Event()

    async def __call__(
        self,
        starting_agent,
        turn_input,
        *,
        max_turns: int = 15,
        approval_handler=None,
        auto_compact: bool = True,
    ):
        self.started.set()

        if self.hold:  # 模拟"这一轮还没跑完"
            while not self.release.is_set():
                await asyncio.sleep(0.05)

        for event in self.events:
            if event.kind == "approval_required":
                yield event
                # 照内核的做法：给完事件就调 handler，并等它返回决定
                self.handler_decision = await approval_handler(object())
                yield StreamEvent(
                    "approval_resolved",
                    {
                        "approved": self.handler_decision.approved,
                        "tool_name": event.data["tool_name"],
                        "reason": self.handler_decision.reason,
                        "always_approve": self.handler_decision.always_approve,
                    },
                )
                continue
            yield event

        # 内核的 done 事件：带回最新 history 和最后接待的 Agent
        yield StreamEvent(
            "done",
            {
                "final_output": self.final_output,
                "last_agent": FakeAgent(self.last_agent_name),
                "history": list(turn_input) + self.history,
            },
        )


@pytest.fixture
def fake_turn(monkeypatch):
    """把外壳唯一调用的 stream_turn 换成假函数（零 token 的关键）。"""
    turn = FakeTurn()
    monkeypatch.setattr(chat_service, "stream_turn", turn)
    return turn


@pytest.fixture
def client():
    """一个带完整开机流程（建表 + 建团队）的测试客户端。

    用 with 进入时，FastAPI 会跑 lifespan；退出时清理。
    """
    with TestClient(app) as test_client:
        yield test_client


def _snapshot(directory: Path) -> dict[str, tuple[int, int]]:
    """记录一个目录下所有文件的（修改时间, 大小），用于对比有没有被改动。"""
    if not directory.exists():
        return {}
    return {
        str(path.relative_to(directory)): (path.stat().st_mtime_ns, path.stat().st_size)
        for path in directory.rglob("*")
        if path.is_file()
    }


@pytest.fixture(scope="session", autouse=True)
def guard_real_data():
    """守卫：整场测试跑完，真实的 data/ 目录必须一个字节都没变。"""
    real_data = PROJECT_ROOT / "data"
    before = _snapshot(real_data)
    yield
    after = _snapshot(real_data)
    assert before == after, "测试改动了真实的 data/ 目录！这违反了铁律。"
