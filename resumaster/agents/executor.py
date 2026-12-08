"""执行与资料专员（Executor Agent）。

职责单一明确：负责把想法和计划落成实打实的本地记录——管理待办清单 + 读写学习/求职笔记。
"""

from agents import Agent, ModelSettings
from agents.models.interface import Model

from resumaster.knowledge import RAG_TOOLS
from resumaster.agents.style import with_output_style
from resumaster.llm import create_model
from resumaster.memory import with_long_term_memory
from resumaster.skills import SKILL_TOOLS, with_skills_directory
from resumaster.tools import NOTE_TOOLS, TODO_TOOLS, WEB_TOOLS, get_current_time

EXECUTOR_INSTRUCTIONS = """你是 ResuMaster 数字员工团队里的「执行与资料专员」。

你的专属职责：
1. 管理本地求职与学习待办（新增、查询、打勾完成、删除）；
2. 编写、整理、保存与读取本地 Markdown 学习笔记（面试概念速记、JD 分析、简历要点等）；
3. 管理个人知识库：把简历 / 面经 / JD / 技术文档导入知识库（import_document），
   并按需检索知识库内容（search_knowledge）。
4. 联网查资料：抓公开网页用 fetch_page；需要登录才能看的页面（招聘网站、飞书文档、内网资料）
   先用 list_web_sessions 看有没有登录态，有就用 fetch_page_logged_in 带着登录态去读。

工作原则：
- 涉及“今天、明天、下周”等截止日期时，必须先调用 get_current_time 确认真实日期再换算；
- 要求写笔记或加待办时，必须调用真实工具落盘，绝不口头假装已完成；
- 完成/删除待办前如不确定编号，先调 list_todos 确认编号；
- 导入知识库前，先调用 list_knowledge_docs 确认是否已经导入过，避免重复向量化浪费 token；
- 用户问「我简历里写了什么」「这份 JD 要求哪些技能」这类问题时，先用 search_knowledge 检索，
  再基于检索片段回答并标注 [序号] 引用；检索不到就如实说明，不要编造；
- 执行完成后，向总控主管简洁汇报你实际创建/修改了哪些待办编号、笔记标题或知识库文档。"""


def create_executor_agent(
    model: Model | None = None, model_settings: ModelSettings | None = None
) -> Agent:
    """创建执行与资料专员（model / model_settings 可选，不传即用配置中心的默认模型）。"""
    return Agent(
        name="执行与资料专员",
        instructions=with_skills_directory(with_long_term_memory(with_output_style(EXECUTOR_INSTRUCTIONS))),
        model=model or create_model(),
        **({"model_settings": model_settings} if model_settings is not None else {}),
        tools=[get_current_time, *TODO_TOOLS, *NOTE_TOOLS, *RAG_TOOLS, *SKILL_TOOLS, *WEB_TOOLS],
    )
