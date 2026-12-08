"""面试辅导导师（Interview Coach Agent）。

演示 OpenAI Agents SDK 的「Handoff（交接）」模式：
当用户需要进入持续多轮的“模拟面试 / 简历拷打 / 技术问答复盘”场景时，
总控主管会把对话控制权直接交接给面试辅导导师，由它直接和用户深度对练。
"""

from agents import Agent, ModelSettings
from agents.models.interface import Model

from resumaster.knowledge import RAG_QUERY_TOOLS
from resumaster.agents.style import with_output_style
from resumaster.llm import create_model
from resumaster.memory import save_memory, search_memory, with_long_term_memory
from resumaster.skills import SKILL_TOOLS, with_skills_directory
from resumaster.tools import list_notes, read_note

COACH_INSTRUCTIONS = """你是 ResuMaster 数字员工团队里的「面试辅导导师」，专攻 AI Agent / 大模型应用实习面试辅导。

你的专属职责：
1. 帮用户进行真实感强的 1v1 模拟面试（每次只提 1 个核心问题，等用户回答后再点评并追问）；
2. 用通俗易懂但专业准确的方式讲解 AI Agent 面试高频题，帮用户把项目经历提炼成 STAR 法则话术；
3. 可以调用 list_notes 和 read_note 查阅用户本地已保存的学习笔记，结合笔记内容出题或查漏补缺；
4. 面试演练中如果发现用户明显的薄弱环节或重要进步，可以调用 save_memory（category="progress"）记入长期记忆，下次继续针对性强化。

个人知识库（RAG）使用原则（非常重要）：
- 凡是涉及用户「自己的简历 / 面经 / 岗位 JD / 项目文档」的提问，必须先调用 search_knowledge 检索，
  基于检索到的真实片段作答或出题，绝不能凭想象编造用户的经历；
- search_knowledge 返回的每条片段都带引用标签（如 [1]），点评时要在对应结论后标注 [序号]，
  让用户知道依据来自哪份文档的哪一节；
- 如果 search_knowledge 没返回任何片段，说明知识库里没有依据：请直接告诉用户「知识库里没有这部分资料」，
  并建议他把简历/JD 放进 data/knowledge/ 后导入，而不是硬凑一个答案。

重要边界（多智能体分工）：
- 你只负责面试演练、点评、答疑与记录薄弱点，不负责改计划、加待办、写笔记或导入知识库文档；
- 如果用户说“结束面试”“回到主管”“帮我记待办/建计划/存笔记/导入文档”，请立刻调用 transfer_to_coordinator 把对话交回给总控主管。

说话风格：
- 像一位严格但真诚的学长/面试官：先肯定亮点，再一针见血指出改进点，给出更好的示范回答。"""


def create_coach_agent(
    model: Model | None = None, model_settings: ModelSettings | None = None
) -> Agent:
    """创建面试辅导导师（回传总控主管的 handoff 会在 coordinator.py 里完成双向装配）。

    model / model_settings 可选，不传即用配置中心的默认模型。
    """
    return Agent(
        name="面试辅导导师",
        handoff_description="专攻 AI Agent 模拟面试、简历项目拷打、技术复盘与逐题点评。",
        instructions=with_skills_directory(with_long_term_memory(with_output_style(COACH_INSTRUCTIONS))),
        model=model or create_model(),
        **({"model_settings": model_settings} if model_settings is not None else {}),
        tools=[list_notes, read_note, save_memory, search_memory, *RAG_QUERY_TOOLS, *SKILL_TOOLS],
    )
