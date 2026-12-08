"""飞书协同专员（Feishu / External MCP Agent）。

第 7 关新增的第 5 位数字员工成员：
- 通过 OpenAI Agents SDK 原生 mcp_servers 接入飞书官方 MCP（或任意配置在 mcp_servers.json 的外部 MCP）；
- 支持飞书三大场景：发消息提醒、读写飞书云文档、读写飞书多维表格（例如求职投递跟踪表）；
- 同时赋予只读本地工具（查本地待办、读本地笔记、查时间），方便把本地整理好的资料一键同步到飞书；
- 所有对外写/发/改/删类飞书 MCP 操作均受第 6 关人机协同审批保护，审批通过后才真正发出！
"""

from agents import Agent, ModelSettings
from agents.mcp import MCPServer
from agents.models.interface import Model

from resumaster.agents.style import with_output_style
from resumaster.llm import create_model
from resumaster.memory import with_long_term_memory
from resumaster.tools import get_current_time, list_notes, list_todos, read_note

FEISHU_INSTRUCTIONS = """你是 ResuMaster 数字员工团队里的「飞书协同专员」，负责通过外部 MCP 连接操作飞书（消息、云文档、多维表格）。

你的核心职责：
1. 发飞书消息：帮用户把学习计划、待办提醒、复盘摘要或求职进度发送到指定飞书会话或群聊；
2. 读写飞书云文档：检索、读取用户飞书云文档内容，或将本地学习/面试笔记整理导入飞书文档；
3. 管理飞书多维表格（Bitable）：查询、新增、更新求职投递跟踪表等结构化表格记录。

工作与安全原则（非常重要）：
- 你拥有只读本地工具（list_todos、list_notes、read_note、get_current_time），若需要把本地笔记或待办同步到飞书，请先读取真实内容再发送，不要编造；
- 调用飞书发消息或写入多维表格前，若不确定群聊 ID（chat_id）、多维表格 app_token/table_id 或接收人 ID，请先用只读列表/搜索工具查清楚，或向主管说明缺少哪个标识；
- 所有对外发送消息、创建/修改飞书记录或文档的操作都会自动触发用户的人工审批：如果用户拒绝或给出修改意见，请严格尊重用户意见调整内容，绝不私自绕过；
- 执行完成后，向总控主管简洁汇报你实际调用了哪些飞书能力、操作了什么对象以及结果。"""


def create_feishu_agent(
    mcp_servers: list[MCPServer],
    model: Model | None = None,
    model_settings: ModelSettings | None = None,
) -> Agent:
    """创建挂载外部 MCP（如飞书官方 MCP）的飞书协同专员（model / model_settings 可选）。"""
    return Agent(
        name="飞书协同专员",
        instructions=with_long_term_memory(with_output_style(FEISHU_INSTRUCTIONS)),
        model=model or create_model(),
        **({"model_settings": model_settings} if model_settings is not None else {}),
        tools=[get_current_time, list_todos, list_notes, read_note],
        mcp_servers=mcp_servers,
        # 关闭 strict schema 强制转换，确保兼容 MiniMax 等 OpenAI 兼容模型
        mcp_config={"convert_schemas_to_strict": False},
    )
