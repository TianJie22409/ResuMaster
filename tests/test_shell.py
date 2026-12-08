"""Web 外壳全链路测试：注册 → 建会话 → SSE 全事件 → 审批 → 落库 → 登出失效。

特点：
- **零 token**：用 conftest.py 里的假 stream_turn 替换真模型，全程不联网；
- **不碰真实数据**：临时数据库 + 临时 DATA_DIR + 不连 MCP，另有守卫断言检查真实 data/ 没被改动；
- **不拉起任何 MCP 子进程**：测试用的 MCP 配置里 servers 是空的。

运行：uv run pytest tests -v   （或双击 test.bat）
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import threading
import time

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import approvals as approval_service
from resumaster.hitl import ApprovalDecision
from resumaster.knowledge import is_embedding_configured
from resumaster.runner import StreamEvent
from resumaster.tools.notes import save_note

# ================= 小工具 =================


def register(client: TestClient, username: str = "tester", password: str = "secret123") -> dict:
    """注册并自动登录；账号已存在就改走登录。"""
    r = client.post("/api/auth/register", json={"username": username, "password": password})
    if r.status_code == 409:
        r = client.post("/api/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


def new_conversation(client: TestClient) -> int:
    r = client.post("/api/conversations")
    assert r.status_code == 200, r.text
    return r.json()["id"]


def read_sse(client: TestClient, conv_id: int, message: str) -> list[dict]:
    """发一句话，把 SSE 帧全部收下来。"""
    frames: list[dict] = []
    with client.stream(
        "POST", f"/api/conversations/{conv_id}/chat", json={"message": message}
    ) as response:
        assert response.status_code == 200, response.text
        assert response.headers["content-type"].startswith("text/event-stream")
        for line in response.iter_lines():
            if line.startswith("data:"):
                frames.append(json.loads(line[5:].strip()))
    return frames


def db_path() -> str:
    """测试用的临时数据库文件路径。"""
    return os.environ["DB_URL"].replace("sqlite:///", "")


def kinds(frames: list[dict]) -> list[str]:
    return [frame["type"] for frame in frames]


def wait_for_pending(client: TestClient, timeout: float = 20) -> dict:
    """轮询"挂起的审批"接口，直到出现一条。

    为什么不用"等审批帧"？因为 TestClient 不是真的流式交付（它把整个响应攒完才给），
    而审批期间流正卡着不结束，所以永远等不到那一帧。轮询这个独立接口就可靠了。
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        pending = client.get("/api/approvals/pending").json()
        if pending:
            return pending[0]
        time.sleep(0.2)
    raise AssertionError("等了很久也没有出现挂起的审批")


# ================= 1. 健康检查 =================


def test_health(client):
    body = client.get("/health").json()
    assert body["ok"] is True
    assert body["db_ready"] is True  # lifespan 里建了表
    assert body["team"] >= 4  # 没连 MCP 时是 4 人
    assert body["mcp"] == 0  # 测试环境不连 MCP


def test_embedding_disabled():
    """确认测试环境没配向量 Key —— 这样上传入库也不会调用任何外部服务。"""
    assert is_embedding_configured() is False


# ================= 2. 注册 / 登录 / 登出 =================


def test_register_login_logout(client):
    user = register(client, "auth_user", "secret123")
    assert set(user) == {"id", "username"}  # 出参里没有密码哈希
    assert client.get("/api/me").json()["username"] == "auth_user"

    # 数据库里存的是哈希，不是明文
    conn = sqlite3.connect(db_path())
    stored = conn.execute(
        "select password_hash from users where username = ?", ("auth_user",)
    ).fetchone()[0]
    conn.close()
    assert stored.startswith("pbkdf2_sha256$")
    assert "secret123" not in stored

    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/me").status_code == 401  # 登出后失效


def test_wrong_password(client):
    register(client, "pw_user", "secret123")
    client.post("/api/auth/logout")
    r = client.post("/api/auth/login", json={"username": "pw_user", "password": "wrongpass"})
    assert r.status_code == 401


# ================= 3. 会话与越权 =================


def test_conversation_crud(client):
    register(client, "conv_user")
    conv_id = new_conversation(client)
    assert conv_id > 0

    listed = client.get("/api/conversations").json()
    assert any(c["id"] == conv_id for c in listed)
    assert client.get(f"/api/conversations/{conv_id}/messages").json() == []


def test_isolation_and_restart(client):
    """越权防护 + 重启后历史仍在（第二个 client 相当于重启服务）。"""
    register(client, "owner", "owner12345")
    conv_id = new_conversation(client)
    assert client.get(f"/api/conversations/{conv_id}/messages").status_code == 200
    client.post("/api/auth/logout")

    # 换一个账号：看不到别人的会话
    register(client, "stranger", "stranger12345")
    assert client.get("/api/conversations").json() == []
    assert client.get(f"/api/conversations/{conv_id}/messages").status_code == 404

    # 回到 owner，重新登录后自己的会话还在（数据在数据库里，不是内存里）
    client.post("/api/auth/logout")
    register(client, "owner", "owner12345")
    assert any(c["id"] == conv_id for c in client.get("/api/conversations").json())


# ================= 4. SSE 全事件 =================


def test_sse_all_events(client, fake_turn):
    register(client, "sse_user")
    conv_id = new_conversation(client)

    fake_turn.events = [
        StreamEvent(
            "context_compacted",
            {
                "before_tokens": 1200,
                "after_tokens": 400,
                "before_turns": 6,
                "after_turns": 2,
                "compacted_turns": 4,
                "used_fallback": False,
                "reason": "超过阈值",
                "summary": "摘要",
            },
        ),
        StreamEvent("agent_change", {"from_agent": "ResuMaster总控主管", "to_agent": "面试辅导导师"}),
        StreamEvent("handoff", {"from_agent": "ResuMaster总控主管", "to_agent": "面试辅导导师"}),
        StreamEvent("tool_call", {"agent_name": "面试辅导导师", "name": "load_skill", "arguments": "{}"}),
        StreamEvent("tool_output", {"agent_name": "面试辅导导师", "output": "技能内容"}),
        StreamEvent("text_delta", {"delta": "你", "agent_name": "面试辅导导师"}),
        StreamEvent("text_delta", {"delta": "好", "agent_name": "面试辅导导师"}),
    ]
    fake_turn.history = [{"role": "assistant", "content": "你好"}]
    fake_turn.last_agent_name = "面试辅导导师"

    frames = read_sse(client, conv_id, "考考我")

    assert kinds(frames) == [
        "compacted",
        "agent_switch",
        "handoff",
        "tool_start",
        "tool_result",
        "text",
        "text",
        "done",
        "end",  # 永远以 end 收尾
    ]
    assert "".join(f["delta"] for f in frames if f["type"] == "text") == "你好"
    assert frames[-2]["last_agent"] == "面试辅导导师"

    # 落库：历史能读回，标题被第一句话改写，last_agent 存进了数据库
    messages = client.get(f"/api/conversations/{conv_id}/messages").json()
    assert [m["role"] for m in messages] == ["user", "assistant"]
    assert messages[0]["content"] == "考考我"
    assert messages[1]["content"] == "你好"
    assert client.get("/api/conversations").json()[0]["title"] == "考考我"

    conn = sqlite3.connect(db_path())
    last_agent = conn.execute(
        "select last_agent from conversations where id = ?", (conv_id,)
    ).fetchone()[0]
    conn.close()
    assert last_agent == "面试辅导导师"


def test_sse_error_becomes_frame(client, fake_turn, monkeypatch):
    """内核抛异常时必须变成 error 帧，而不是静默断流。"""

    async def boom(*args, **kwargs):
        raise RuntimeError("假模型炸了")
        yield  # pragma: no cover - 让它成为异步生成器

    monkeypatch.setattr("app.services.chats.stream_turn", boom)
    register(client, "err_user")
    conv_id = new_conversation(client)

    frames = read_sse(client, conv_id, "你好")
    assert "error" in kinds(frames)
    assert "假模型炸了" in next(f["message"] for f in frames if f["type"] == "error")
    assert kinds(frames)[-1] == "end"  # 出错也补 end 帧
    # 用户的话不能丢
    messages = client.get(f"/api/conversations/{conv_id}/messages").json()
    assert messages[0]["content"] == "你好"


# ================= 5. 人工审批 =================


def test_approval_reject_continues_same_stream(client, fake_turn):
    """AI 要删待办 → 流暂停 → 拒绝 → 同一条流继续跑完。"""
    register(client, "appr_user")
    conv_id = new_conversation(client)

    fake_turn.events = [
        StreamEvent("tool_call", {"agent_name": "执行与资料专员", "name": "delete_todo", "arguments": '{"todo_id": 1}'}),
        StreamEvent(
            "approval_required",
            {
                "tool_name": "delete_todo",
                "agent_name": "执行与资料专员",
                "arguments": '{"todo_id": 1}',
                "interruption": object(),  # 真实内核给的是对象，不能进 JSON
            },
        ),
        StreamEvent("text_delta", {"delta": "好的，那就不删了。", "agent_name": "ResuMaster总控主管"}),
    ]

    frames: list[dict] = []
    errors: list[Exception] = []

    def run_stream() -> None:
        try:
            frames.extend(read_sse(client, conv_id, "把 1 号待办删掉"))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    worker = threading.Thread(target=run_stream, daemon=True)
    worker.start()

    # 等审批挂起：出现了就说明内核已经停在"等审批"这一步
    ticket = wait_for_pending(client)
    assert worker.is_alive(), "流应该还停着（没人点按钮就不该结束）"
    approval_id = ticket["approval_id"]
    assert ticket["tool"] == "delete_todo"
    assert "删除" in ticket["risk"]

    # 换账号提交 → 404（越权防护）
    client.post("/api/auth/logout")
    register(client, "appr_other", "other12345")
    assert client.post(f"/api/approvals/{approval_id}", json={"action": "approve"}).status_code == 404
    client.post("/api/auth/logout")
    register(client, "appr_user")

    # 拒绝并附意见 → 200；重复提交 → 409
    r = client.post(
        f"/api/approvals/{approval_id}", json={"action": "reject", "reason": "先别删"}
    )
    assert r.status_code == 200, r.text
    assert client.post(f"/api/approvals/{approval_id}", json={"action": "approve"}).status_code == 409

    worker.join(30)
    assert not errors, errors

    # 审批帧带着号码牌和风险说明
    frame = next(f for f in frames if f["type"] == "approval_required")
    assert frame["approval_id"] == approval_id
    assert "删除" in frame["risk"]

    # 同一条流继续跑完
    assert kinds(frames)[-1] == "end"
    resolved = next(f for f in frames if f["type"] == "approval_resolved")
    assert resolved["approved"] is False
    assert "先别删" in resolved["reason"]
    assert "text" in kinds(frames)
    # 内核真的收到了"拒绝 + 意见"
    assert fake_turn.handler_decision.approved is False
    assert "先别删" in fake_turn.handler_decision.reason
    # 挂起列表已清空
    assert client.get("/api/approvals/pending").json() == []


def test_approval_always_approve(client, fake_turn):
    """「始终放行」：内核收到 always_approve=True。"""
    register(client, "always_user")
    conv_id = new_conversation(client)
    fake_turn.events = [
        StreamEvent(
            "approval_required",
            {
                "tool_name": "delete_todo",
                "agent_name": "执行与资料专员",
                "arguments": "{}",
                "interruption": object(),
            },
        )
    ]

    frames: list[dict] = []

    def run_stream() -> None:
        frames.extend(read_sse(client, conv_id, "删掉"))

    worker = threading.Thread(target=run_stream, daemon=True)
    worker.start()

    ticket = wait_for_pending(client)
    approval_id = ticket["approval_id"]
    assert client.post(f"/api/approvals/{approval_id}", json={"action": "always"}).status_code == 200

    worker.join(30)
    assert kinds(frames)[-1] == "end"
    assert fake_turn.handler_decision.approved is True
    assert fake_turn.handler_decision.always_approve is True


def test_approval_unknown_id(client):
    register(client, "unknown_user")
    assert client.post("/api/approvals/deadbeef", json={"action": "approve"}).status_code == 404


def test_approval_service_rejects_other_user():
    """服务层：别人的号码牌不能处理（抛 PermissionError，由路由翻译成 404）。"""

    async def scenario() -> None:
        ticket = approval_service.create(
            conversation_id=1,
            user_id=1,
            tool_name="delete_todo",
            agent_name="执行与资料专员",
            arguments="{}",
        )
        with pytest.raises(PermissionError):
            approval_service.resolve(ticket.approval_id, 2, ApprovalDecision(approved=True))
        with pytest.raises(LookupError):
            approval_service.resolve("不存在", 1, ApprovalDecision(approved=True))
        # 主人可以正常处理
        approval_service.resolve(ticket.approval_id, 1, ApprovalDecision(approved=True))
        assert ticket.resolved is True
        with pytest.raises(RuntimeError):  # 重复处理
            approval_service.resolve(ticket.approval_id, 1, ApprovalDecision(approved=True))

    asyncio.run(scenario())


# ================= 6. 防重入锁 =================


def test_reentrancy_lock(client, fake_turn):
    """上一轮没跑完，同一会话再发一条 → 409；跑完放锁后可以再发。"""
    register(client, "lock_user")
    conv_id = new_conversation(client)
    fake_turn.hold = True  # 让这一轮卡住不结束
    fake_turn.history = [{"role": "assistant", "content": "第一轮回答"}]

    frames: list[dict] = []

    def run_stream() -> None:
        frames.extend(read_sse(client, conv_id, "第一条"))

    worker = threading.Thread(target=run_stream, daemon=True)
    worker.start()
    assert fake_turn.started.wait(20), "第一轮没跑起来"

    r = client.post(f"/api/conversations/{conv_id}/chat", json={"message": "第二条"})
    assert r.status_code == 409
    assert "处理中" in r.json()["detail"]

    fake_turn.release.set()  # 放行第一轮
    worker.join(30)
    assert kinds(frames)[-1] == "end"

    # 锁已释放：现在可以再发一条
    fake_turn.hold = False
    frames2 = read_sse(client, conv_id, "第三条")
    assert kinds(frames2)[-1] == "end"


# ================= 7. 看板 =================


def test_dashboard_panels(client):
    register(client, "dash_user")
    for name in ["team", "plan", "todos", "notes", "memories", "knowledge", "skills", "mcp"]:
        r = client.get(f"/api/dashboard/{name}")
        assert r.status_code == 200, f"{name}: {r.text}"
        assert isinstance(r.json(), dict)

    team = client.get("/api/dashboard/team").json()
    assert team["count"] >= 4
    assert any(m["name"] == "ResuMaster总控主管" for m in team["members"])
    assert client.get("/api/dashboard/mcp").json()["active"] == []  # 测试不连 MCP


def test_dashboard_requires_login():
    with TestClient(app) as anonymous:
        assert anonymous.get("/api/dashboard/team").status_code == 401
        assert anonymous.get("/api/knowledge/upload").status_code in (401, 405)


# ================= 8. 知识库上传 =================


def test_upload_md_and_reject_exe(client):
    register(client, "upload_user")

    r = client.post(
        "/api/knowledge/upload",
        files={"file": ("测试文档.md", "# 标题\n\n这是一段足够长的正文内容，用来切块。\n", "text/markdown")},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "imported"
    assert body["document"]["chunk_count"] > 0
    assert body["vectorized"] is False  # 测试环境没配向量 Key

    # 知识库面板里多了一篇
    knowledge = client.get("/api/dashboard/knowledge").json()
    assert knowledge["count"] == 1
    assert knowledge["embedding_configured"] is False

    # .exe 被拦下
    r = client.post(
        "/api/knowledge/upload",
        files={"file": ("evil.exe", b"MZ\x90\x00", "application/octet-stream")},
    )
    assert r.status_code == 400
    assert "不支持" in r.json()["detail"]


# ================= 9. 看板详情（点进去看） =================


def test_dashboard_details(client):
    """笔记全文 / 技能全文 / 知识库文档切块；不存在的要 404。"""
    register(client, "detail_user")

    # 先造一篇笔记和一份知识库文档
    save_note.__wrapped__(title="详情测试笔记", content="# 标题\n\n这是笔记正文。\n")
    r = client.post(
        "/api/knowledge/upload",
        files={
            "file": (
                "详情测试文档.md",
                "# 章节一\n\n正文内容一。\n\n## 章节二\n\n正文内容二。\n",
                "text/markdown",
            )
        },
    )
    assert r.status_code == 200, r.text
    doc_id = r.json()["document"]["doc_id"]

    # 笔记全文
    r = client.get("/api/dashboard/notes/详情测试笔记")
    assert r.status_code == 200, r.text
    assert "这是笔记正文" in r.json()["content"]

    # 技能全文（技能来自项目里的 skills/ 目录）
    skills = client.get("/api/dashboard/skills").json()["skills"]
    assert skills, "项目里应该至少有一个技能"
    r = client.get(f"/api/dashboard/skills/{skills[0]['name']}")
    assert r.status_code == 200, r.text
    assert r.json()["body"].strip()

    # 知识库文档详情：元信息 + 切块
    r = client.get(f"/api/dashboard/knowledge/{doc_id}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["document"]["doc_id"] == doc_id
    assert len(body["chunks"]) == body["document"]["chunk_count"]
    assert all(chunk["content"] for chunk in body["chunks"])

    # 不存在的 → 404
    assert client.get("/api/dashboard/notes/不存在的笔记").status_code == 404
    assert client.get("/api/dashboard/skills/no-such-skill").status_code == 404
    assert client.get("/api/dashboard/knowledge/9999").status_code == 404


def test_dashboard_details_require_login():
    with TestClient(app) as anonymous:
        assert anonymous.get("/api/dashboard/notes/x").status_code == 401
        assert anonymous.get("/api/dashboard/skills/x").status_code == 401
        assert anonymous.get("/api/dashboard/knowledge/1").status_code == 401


# ================= 10. 斜杠命令（打 / 联想） =================


def test_commands_list(client):
    """候选 = 自带命令 + 内核技能目录。"""
    register(client, "cmd_user")
    r = client.get("/api/commands")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["count"] == len(body["commands"])

    names = {c["name"] for c in body["commands"]}
    assert {"help", "skills", "skill", "home", "new", "dash"} <= names
    assert {c["kind"] for c in body["commands"]} == {"builtin", "skill"}
    # 技能来自项目里的 skills/ 目录，至少有一个
    assert any(c["kind"] == "skill" and c["description"] for c in body["commands"])


def test_commands_require_login():
    with TestClient(app) as anonymous:
        assert anonymous.get("/api/commands").status_code == 401


def test_home_resets_receiver(client, fake_turn):
    """/home：把"谁在接待"清空，下一轮回到总控主管；别人的会话回 404。"""
    register(client, "home_user")
    conv_id = new_conversation(client)

    # 先跑一轮，让 AI 交接给导师（last_agent 被写进数据库）
    fake_turn.last_agent_name = "面试辅导导师"
    read_sse(client, conv_id, "考考我")

    conn = sqlite3.connect(db_path())
    assert conn.execute(
        "select last_agent from conversations where id = ?", (conv_id,)
    ).fetchone()[0] == "面试辅导导师"
    conn.close()

    r = client.post(f"/api/conversations/{conv_id}/home")
    assert r.status_code == 200, r.text

    conn = sqlite3.connect(db_path())
    assert conn.execute(
        "select last_agent from conversations where id = ?", (conv_id,)
    ).fetchone()[0] is None
    conn.close()

    # 越权：换账号来调 → 404
    client.post("/api/auth/logout")
    register(client, "home_other", "other12345")
    assert client.post(f"/api/conversations/{conv_id}/home").status_code == 404


# ================= 11. 自定义模型 =================


def model_payload(**overrides) -> dict:
    """一份合法的"自定义模型"表单。"""
    payload = {
        "name": "我的 DeepSeek",
        "provider": "DeepSeek",
        "protocol": "chat_completions",
        "base_url": "https://api.deepseek.com/v1",
        "api_key": "sk-abcdefghijklmnop",
        "model": "deepseek-chat",
        "reasoning_effort": "high",
        "context_window": 64000,
    }
    payload.update(overrides)
    return payload


def test_model_config_crud_and_masking(client):
    """增删改查 + 设默认 + 密钥只给掩码。"""
    register(client, "model_user")

    r = client.post("/api/models", json=model_payload())
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["api_key_masked"] == "sk-a****mnop"
    assert "api_key" not in body  # 密钥绝不回传前端
    assert body["is_default"] is True  # 第一个配置自动当默认
    first_id = body["id"]

    # 数据库里按用户要求是明文存的
    conn = sqlite3.connect(db_path())
    stored = conn.execute(
        "select api_key from model_configs where id = ?", (first_id,)
    ).fetchone()[0]
    conn.close()
    assert stored == "sk-abcdefghijklmnop"

    # 新增时不给 Key → 400
    assert client.post("/api/models", json=model_payload(name="空的", api_key="")).status_code == 400

    # 第二个配置：不会抢走默认
    second = client.post("/api/models", json=model_payload(name="第二个", model="deepseek-reasoner")).json()
    assert second["is_default"] is False

    # 设默认：排到最前，且只有一个默认
    assert client.post(f"/api/models/{second['id']}/default").status_code == 200
    listed = client.get("/api/models").json()
    assert [item["is_default"] for item in listed] == [True, False]
    assert listed[0]["id"] == second["id"]

    # 修改：Key 留空 = 沿用原来的
    r = client.put(f"/api/models/{first_id}", json=model_payload(name="改过名字", api_key=""))
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "改过名字"
    assert r.json()["api_key_masked"] == "sk-a****mnop"

    # 删除默认 → 剩下的自动顶上来
    assert client.delete(f"/api/models/{second['id']}").status_code == 200
    left = client.get("/api/models").json()
    assert len(left) == 1 and left[0]["is_default"] is True


def test_model_config_validation_and_isolation(client):
    """填写不合格 → 422；别人的配置 → 404。"""
    register(client, "model_owner")

    assert client.post("/api/models", json=model_payload(protocol="grpc")).status_code == 422
    assert client.post("/api/models", json=model_payload(reasoning_effort="ultra")).status_code == 422
    assert client.post("/api/models", json=model_payload(context_window=10)).status_code == 422
    assert client.post("/api/models", json=model_payload(base_url="x")).status_code == 422

    config_id = client.post("/api/models", json=model_payload()).json()["id"]

    client.post("/api/auth/logout")
    register(client, "model_stranger", "stranger12345")
    assert client.get("/api/models").json() == []
    assert client.put(f"/api/models/{config_id}", json=model_payload()).status_code == 404
    assert client.delete(f"/api/models/{config_id}").status_code == 404
    assert client.post(f"/api/models/{config_id}/default").status_code == 404
    assert client.post(f"/api/models/{config_id}/test").status_code == 404


def test_models_require_login():
    with TestClient(app) as anonymous:
        assert anonymous.get("/api/models").status_code == 401


def test_chat_uses_custom_model(client, fake_turn, monkeypatch):
    """配了默认模型后，发消息时整队都换成它，思考强度也一起带上。"""
    import app.services.team as team_service
    from resumaster.agents import create_team as real_create_team

    calls: list[dict] = []

    def spy(*args, **kwargs):
        calls.append(kwargs)
        return real_create_team(*args, **kwargs)

    monkeypatch.setattr(team_service, "create_team", spy)

    register(client, "custom_user")
    client.post("/api/models", json=model_payload())
    conv_id = new_conversation(client)
    frames = read_sse(client, conv_id, "你好")
    assert kinds(frames)[-1] == "end"

    assert calls, "应该按自定义模型重新装配了一支团队"
    model = calls[-1]["model"]
    assert model.model == "deepseek-chat"
    assert str(model._client.base_url).rstrip("/") == "https://api.deepseek.com/v1"
    assert calls[-1]["model_settings"].reasoning.effort == "high"


def test_kernel_default_team_unchanged():
    """内核不传参数时行为不变（命令行版本靠的就是这个）。"""
    from resumaster.agents import create_team

    _, team = create_team()
    assert set(team) == {"coordinator", "planner", "executor", "coach"}


# ================= 12. 联网工具 =================


def test_html_to_text():
    """HTML → 纯文本：脚本、样式、标题栏里的东西都不能混进正文。"""
    from resumaster.tools.web import html_to_text

    html = """
    <html><head><title>网页标题</title><style>p{color:red}</style></head>
    <body>
      <h1>大标题</h1>
      <script>var secret = 1;</script>
      <p>第一段   内容</p>
      <p>第二段</p>
    </body></html>
    """
    text = html_to_text(html)
    assert "var secret" not in text
    assert "color:red" not in text
    assert "网页标题" not in text  # 标题单独抠出来，不混进正文
    assert "大标题" in text
    assert "第一段 内容" in text  # 连续空格被合并
    assert "\n\n" not in text  # 空行被合并


def test_fetch_page(monkeypatch):
    """公开网页抓取：拒绝非法网址；正文超长会截断。"""
    import resumaster.tools.web as web

    # 只认 http / https
    result = asyncio.run(web.fetch_page.__wrapped__(url="file:///etc/passwd"))
    assert "只支持" in result["error"]

    # 把真正发请求的函数换成假的（测试绝不联网）
    monkeypatch.setattr(
        web,
        "_download",
        lambda url: {
            "url": url,
            "status": 200,
            "title": "假网页",
            "text": "正文" * 10,
            "waited_seconds": 0.0,
        },
    )
    result = asyncio.run(web.fetch_page.__wrapped__(url="https://example.com", max_chars=500))
    assert result["title"] == "假网页"
    assert result["text"].startswith("正文")
    assert result["truncated"] is False

    monkeypatch.setattr(
        web,
        "_download",
        lambda url: {
            "url": url,
            "status": 200,
            "title": "长网页",
            "text": "字" * 5000,
            "waited_seconds": 0.0,
        },
    )
    result = asyncio.run(web.fetch_page.__wrapped__(url="https://example.com", max_chars=500))
    assert result["truncated"] is True
    assert len(result["text"]) == 500


def test_web_session_files():
    """登录态放在临时 DATA_DIR 的 web_sessions/ 里；没登录态时如实报错。"""
    import resumaster.tools.web as web

    assert web.list_saved_sessions() == []

    # 没登录态 → 带登录态抓取直接拒绝，并告诉用户怎么登录
    result = asyncio.run(
        web.fetch_page_logged_in.__wrapped__(url="https://example.com", site="boss")
    )
    assert "还没有" in result["error"] and "联网登录" in result["error"]

    # 名字里的空格会被清洗成下划线，文件一定落在 web_sessions/ 里
    path = web.session_path("boss 直聘")
    assert path.parent.name == "web_sessions"
    assert path.name == "boss_直聘.json"
    path.write_text('{"cookies": []}', encoding="utf-8")

    listed = web.list_web_sessions.__wrapped__()
    assert listed["count"] == 1
    assert listed["sessions"][0]["site"] == "boss_直聘"

    assert web.delete_saved_session("boss 直聘") is True
    assert web.delete_saved_session("boss 直聘") is False


def test_team_has_web_tools():
    """主管和执行专员都拿到了联网工具。"""
    from resumaster.agents import create_team

    _, team = create_team()
    web_names = {"fetch_page", "fetch_page_logged_in", "list_web_sessions"}
    assert web_names <= {tool.name for tool in team["coordinator"].tools}
    assert web_names <= {tool.name for tool in team["executor"].tools}


def test_web_session_endpoints(client, monkeypatch):
    """界面上的"联网登录"接口；测试里把真正弹浏览器的函数换掉。"""
    import app.services.web_sessions as service

    register(client, "web_user")
    assert client.get("/api/web-sessions").json() == {"count": 0, "sessions": []}

    async def fake_login(site: str, login_url: str, timeout_seconds: int = 300) -> dict:
        return {"ok": True, "site": site, "detail": "假登录成功"}

    monkeypatch.setattr(service, "login_and_save", fake_login)
    r = client.post(
        "/api/web-sessions/login",
        json={"site": "boss", "login_url": "https://example.com/login"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["ok"] is True

    # 删一个不存在的 → 404
    assert client.delete("/api/web-sessions/nope").status_code == 404


def test_web_sessions_require_login():
    with TestClient(app) as anonymous:
        assert anonymous.get("/api/web-sessions").status_code == 401


# ================= 13. 会话置顶 / 改名 / 删除 =================


def test_conversation_pin_and_rename(client):
    register(client, "ops_user")
    first = new_conversation(client)
    second = new_conversation(client)
    third = new_conversation(client)

    # 默认都不置顶，最新的排最前
    listed = client.get("/api/conversations").json()
    assert [c["id"] for c in listed] == [third, second, first]
    assert all(c["pinned"] is False for c in listed)

    # 置顶最早那个 → 它排到最前面
    assert client.post(f"/api/conversations/{first}/pin", json={"pinned": True}).status_code == 200
    listed = client.get("/api/conversations").json()
    assert [c["id"] for c in listed] == [first, third, second]
    assert listed[0]["pinned"] is True

    # 取消置顶 → 回到原来的顺序
    assert client.post(f"/api/conversations/{first}/pin", json={"pinned": False}).status_code == 200
    assert [c["id"] for c in client.get("/api/conversations").json()] == [third, second, first]

    # 改名
    assert client.patch(f"/api/conversations/{second}", json={"title": "面试复盘"}).status_code == 200
    titles = {c["id"]: c["title"] for c in client.get("/api/conversations").json()}
    assert titles[second] == "面试复盘"

    # 空名字 / 太长的名字 → 422
    assert client.patch(f"/api/conversations/{second}", json={"title": ""}).status_code == 422
    assert client.patch(f"/api/conversations/{second}", json={"title": "字" * 200}).status_code == 422


def test_conversation_delete_removes_messages(client, fake_turn):
    """删除会话时，它里面的聊天记录必须一起删掉，不能留下"没主人的"消息。"""
    register(client, "ops_del_user")
    conv_id = new_conversation(client)
    read_sse(client, conv_id, "你好")
    assert client.get(f"/api/conversations/{conv_id}/messages").json()

    assert client.delete(f"/api/conversations/{conv_id}").status_code == 200
    assert client.get(f"/api/conversations/{conv_id}/messages").status_code == 404
    assert client.get("/api/conversations").json() == []

    conn = sqlite3.connect(db_path())
    left = conn.execute(
        "select count(*) from messages where conversation_id = ?", (conv_id,)
    ).fetchone()[0]
    conn.close()
    assert left == 0


def test_conversation_ops_isolation(client):
    """别人的会话：置顶 / 改名 / 删除一律 404。"""
    register(client, "ops_owner")
    conv_id = new_conversation(client)
    client.post("/api/auth/logout")

    register(client, "ops_stranger", "stranger12345")
    assert client.post(f"/api/conversations/{conv_id}/pin", json={"pinned": True}).status_code == 404
    assert client.patch(f"/api/conversations/{conv_id}", json={"title": "x"}).status_code == 404
    assert client.delete(f"/api/conversations/{conv_id}").status_code == 404


def test_cannot_delete_running_conversation(client, fake_turn):
    """正在回答中的会话不让删（否则那一轮跑完会把消息写回一个不存在的会话）。"""
    register(client, "ops_lock_user")
    conv_id = new_conversation(client)
    fake_turn.hold = True

    frames: list[dict] = []

    def run_stream() -> None:
        frames.extend(read_sse(client, conv_id, "第一条"))

    worker = threading.Thread(target=run_stream, daemon=True)
    worker.start()
    assert fake_turn.started.wait(20), "第一轮没跑起来"

    r = client.delete(f"/api/conversations/{conv_id}")
    assert r.status_code == 409
    assert "回答中" in r.json()["detail"]

    fake_turn.release.set()
    worker.join(30)
    assert kinds(frames)[-1] == "end"


# ================= 14. 多模态传图 =================

# 一张 1x1 的透明 PNG（够小，只用来验证"图能跟着消息一起送到内核"）
TINY_PNG = (
    "data:image/png;base64,"
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def test_build_user_item():
    """没图就是普通文字消息；有图就变成"文字块 + 图片块"。"""
    from app.services.chats import _build_user_item

    assert _build_user_item("你好", None) == {"role": "user", "content": "你好"}
    assert _build_user_item("你好", []) == {"role": "user", "content": "你好"}

    item = _build_user_item("看图", [TINY_PNG])
    assert item["role"] == "user"
    assert item["content"][0] == {"type": "input_text", "text": "看图"}
    assert item["content"][1] == {"type": "input_image", "image_url": TINY_PNG}


def test_chat_with_images(client, fake_turn):
    """带图发消息：历史里能看到"附 1 张图片"，原始 JSON 里真的带着图片块。"""
    register(client, "image_user")
    conv_id = new_conversation(client)

    frames: list[dict] = []
    with client.stream(
        "POST",
        f"/api/conversations/{conv_id}/chat",
        json={"message": "这张图是什么？", "images": [TINY_PNG]},
    ) as response:
        assert response.status_code == 200, response.text
        for line in response.iter_lines():
            if line.startswith("data:"):
                frames.append(json.loads(line[5:].strip()))
    assert kinds(frames)[-1] == "end"

    messages = client.get(f"/api/conversations/{conv_id}/messages").json()
    assert messages[0]["content"] == "这张图是什么？（附 1 张图片）"

    conn = sqlite3.connect(db_path())
    raw = conn.execute(
        "select item_json from messages where conversation_id = ? and role = 'user'",
        (conv_id,),
    ).fetchone()[0]
    conn.close()
    assert "input_image" in raw
    assert TINY_PNG[:40] in raw


def test_image_validation(client):
    """图片只认内嵌 data URL、最多 4 张、单张不能太大。"""
    register(client, "image_bad_user")
    conv_id = new_conversation(client)

    def post(images: list[str]):
        return client.post(
            f"/api/conversations/{conv_id}/chat", json={"message": "看图", "images": images}
        )

    assert post(["https://example.com/a.png"]).status_code == 422  # 不是内嵌图
    assert post([TINY_PNG] * 5).status_code == 422  # 超过 4 张
    assert post(["data:image/png;base64," + "A" * 2_000_001]).status_code == 422  # 太大
