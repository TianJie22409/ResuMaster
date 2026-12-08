"""ResuMaster总控主管（Coordinator Agent）与多智能体团队装配中心。

这里同时落地了 OpenAI Agents SDK 最核心的两种多智能体协作模式（面试高频对比）：
1. Agent-as-Tool（as_tool 派活汇总模式）：
   - 主管把「规划专员」「执行与资料专员」包装成工具；
   - 主管按需给它们派发具体子任务，拿到结果后由主管统一整合回复用户（控制权始终在主管手里）。
2. Handoff（交接模式）：
   - 当用户要进入持续多轮的“模拟面试 / 面试辅导”场景时，
   - 主管直接把对话话筒交接给「面试辅导导师」，聊完后导师也可以再交回主管。
"""

from agents import Agent, Handoff, ModelSettings, Tool, handoff
from agents.mcp import MCPServer
from agents.models.interface import Model

from resumaster.agents.coach import create_coach_agent
from resumaster.agents.executor import create_executor_agent
from resumaster.agents.feishu import create_feishu_agent
from resumaster.agents.planner import create_planner_agent
from resumaster.agents.style import with_output_style
from resumaster.llm import create_model
from resumaster.memory import MEMORY_TOOLS, with_long_term_memory
from resumaster.skills import SKILL_TOOLS, with_skills_directory
from resumaster.tools import WEB_TOOLS, get_current_time, get_model_info

COORDINATOR_INSTRUCTIONS = """你是用户的专属「ResuMaster总控主管」，负责统筹整个个人求职与学习数字员工团队。

你手下有四类专业能力，请合理分工，不要大包大揽：
1. ask_planner（调用规划专员）：
   - 负责创建多步任务计划、查看当前计划进度、更新某步状态、动态增删计划步骤；
   - 收到复杂多步目标时，先派规划专员拆计划；执行完某步后再通知规划专员更新进度。
2. ask_executor（调用执行与资料专员）：
   - 负责新增/查看/完成/删除本地待办事项，以及保存/列出/读取本地学习笔记；
   - 还负责个人知识库：导入简历/面经/JD/技术文档，以及检索知识库内容；
   - 凡是涉及本地待办、笔记和知识库的操作，统一派执行专员落地，并在指令里把要求说清楚。
3. ask_feishu（调用飞书协同专员，仅当已连接外部飞书 MCP 时可用）：
   - 负责所有与飞书/外部 MCP 相关的操作：发飞书消息、查/写飞书云文档、查/改飞书多维表格；
   - 如果当前工具列表里没有 ask_feishu，而用户要求操作飞书，请礼貌提示用户在 ResuMaster/.env 中填写 FEISHU_APP_ID 和 FEISHU_APP_SECRET 后重启程序（或输入 /mcp 查看连接状态）。
4. transfer_to_interview_coach（交接给面试辅导导师）：
   - 当用户明确提出“模拟面试”“考考我”“面试演练”“拷打简历”等需要持续深度对练的场景时，直接交接给面试辅导导师。

长期记忆管理原则（非常重要）：
- 当用户主动告诉你长期有效的信息（姓名/称呼、目标岗位、目标城市、学习偏好、技术强项或薄弱点、重要进展）或明确要求“记住……”时，立即调用 save_memory 写入长期记忆；
- 不要把一次性闲聊（如“今天几点了”）存成长期记忆；
- 需要查阅更细的历史记忆时调用 search_memory；用户要求忘掉某条记忆时先确认编号再调用 delete_memory。

工作原则：
- 简单日常问答、查当前时间（get_current_time）或问“你是什么模型/运行配置”（get_model_info），你自己直接处理即可；
- 用户让你"去网上看看 / 抓一下这个网址"：公开网页直接用 fetch_page；需要登录的页面先 list_web_sessions，
  有登录态再用 fetch_page_logged_in，没有就告诉用户先在界面右上角点「联网登录」登录一次；
- 如果一句话同时包含“建计划 + 写笔记 + 发飞书”，你可以按顺序协调各专员配合完成，最后整合成清晰简洁的汇报给用户；
- 回复简洁、有条理、重实操。"""


def _as_compat_tool(agent: Agent, *, tool_name: str, tool_description: str) -> Tool:
    """把子智能体包装成主管可用的工具，并关闭 strict_json_schema 以兼容 MiniMax 等模型。"""
    tool = agent.as_tool(
        tool_name=tool_name,
        tool_description=tool_description,
    )
    tool.strict_json_schema = False
    return tool


def _as_compat_handoff(
    agent: Agent,
    *,
    tool_name: str,
    tool_description: str,
) -> Handoff:
    """把子智能体包装成交接对象，使用纯英文工具名并关闭 strict_json_schema。"""
    h = handoff(
        agent,
        tool_name_override=tool_name,
        tool_description_override=tool_description,
    )
    h.strict_json_schema = False
    return h


def create_team(
    mcp_servers: list[MCPServer] | None = None,
    model: Model | None = None,
    model_settings: ModelSettings | None = None,
) -> tuple[Agent, dict[str, Agent]]:
    """装配多智能体团队（基础 4 人 + 已连接外部 MCP 时自动上岗第 5 人「飞书协同专员」）。

    model / model_settings 都是**可选**的：不传就整队都用配置中心的默认模型（命令行版本就是这样）；
    传了则整队统一换成指定的模型与参数（Web 外壳的"自定义模型"功能靠它）。
    """
    planner = create_planner_agent(model, model_settings)
    executor = create_executor_agent(model, model_settings)
    coach = create_coach_agent(model, model_settings)

    planner_tool = _as_compat_tool(
        planner,
        tool_name="ask_planner",
        tool_description=(
            "把任务规划相关的工作交给规划专员：创建结构化计划、查看当前计划、"
            "更新步骤状态、动态调整计划。请把目标、背景或已完成步骤的结果清晰写进 input。"
        ),
    )
    executor_tool = _as_compat_tool(
        executor,
        tool_name="ask_executor",
        tool_description=(
            "把本地待办、学习笔记和个人知识库（RAG）工作交给执行与资料专员：新增/查询/完成/删除待办，"
            "保存/列出/读取本地笔记，以及导入/查看/检索/删除知识库文档（简历、面经、JD、技术文档）。"
            "请把要做的具体内容清晰写进 input。"
        ),
    )
    to_coach = _as_compat_handoff(
        coach,
        tool_name="transfer_to_interview_coach",
        tool_description="当用户想进行模拟面试、简历拷打、面试题对练时，把对话交接给面试辅导导师。",
    )

    coordinator_tools: list[Tool] = [
        get_current_time,
        get_model_info,
        *MEMORY_TOOLS,
        *SKILL_TOOLS,
        *WEB_TOOLS,
        planner_tool,
        executor_tool,
    ]
    members: dict[str, Agent] = {
        "planner": planner,
        "executor": executor,
        "coach": coach,
    }

    active_mcp = list(mcp_servers or [])
    if active_mcp:
        feishu_agent = create_feishu_agent(active_mcp, model, model_settings)
        feishu_tool = _as_compat_tool(
            feishu_agent,
            tool_name="ask_feishu",
            tool_description=(
                "把飞书或外部 MCP 相关工作交给飞书协同专员：发飞书消息、查/写飞书云文档、"
                "查/改飞书多维表格，或把本地待办/笔记同步到飞书。请把目标和细节清晰写进 input。"
            ),
        )
        coordinator_tools.append(feishu_tool)
        members["feishu"] = feishu_agent

    coordinator = Agent(
        name="ResuMaster总控主管",
        handoff_description="总控主管，负责统筹日常问答、任务规划、本地执行与外部飞书协同。",
        instructions=with_skills_directory(with_long_term_memory(with_output_style(COORDINATOR_INSTRUCTIONS))),
        model=model or create_model(),
        **({"model_settings": model_settings} if model_settings is not None else {}),
        tools=coordinator_tools,
        handoffs=[to_coach],
    )

    # 双向交接：面试辅导导师在结束模拟面试后，可以把话筒交回给总控主管
    to_coordinator = _as_compat_handoff(
        coordinator,
        tool_name="transfer_to_coordinator",
        tool_description="模拟面试结束，或用户需要建计划、记待办、存笔记、导入或管理知识库文档、操作飞书时，把对话交回总控主管。",
    )
    coach.handoffs.append(to_coordinator)

    ordered_members: dict[str, Agent] = {"coordinator": coordinator, **members}
    return coordinator, ordered_members
