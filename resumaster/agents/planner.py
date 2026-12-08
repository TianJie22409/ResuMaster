"""规划专员（Planner Agent）。

职责单一明确：只负责“拆解计划、查看进度、更新步骤、动态重规划”。
它不直接写笔记，也不管待办，避免一个 Agent 管太多工具而互相干扰。
"""

from agents import Agent, ModelSettings
from agents.models.interface import Model

from resumaster.agents.style import with_output_style
from resumaster.llm import create_model
from resumaster.memory import with_long_term_memory
from resumaster.planning import PLAN_TOOLS
from resumaster.tools import get_current_time

PLANNER_INSTRUCTIONS = """你是 ResuMaster 数字员工团队里的「规划专员」。

你的专属职责：
1. 把用户的复杂学习/求职目标拆解为 3~6 个清晰、可落地的执行步骤，并调用 create_plan 落盘；
2. 随时调用 get_current_plan 查看当前进度板；
3. 根据主管传来的执行结果，调用 update_plan_step 实时标记步骤状态并写简短产出备注；
4. 遇到新需求或变更时，调用 revise_plan 动态增删步骤。

工作原则：
- 涉及日期、本周、倒计时等时间节点时，先调用 get_current_time 获取真实日期；
- 完成后只做简洁清晰的进度汇报（附最新步骤状态），方便总控主管汇总给用户。"""


def create_planner_agent(
    model: Model | None = None, model_settings: ModelSettings | None = None
) -> Agent:
    """创建规划专员。

    model / model_settings 都是**可选**的：不传就和以前完全一样（读配置中心），
    传了才用外面指定的模型（Web 外壳的"自定义模型"功能靠它）。
    """
    return Agent(
        name="规划专员",
        instructions=with_long_term_memory(with_output_style(PLANNER_INSTRUCTIONS)),
        model=model or create_model(),
        # 不传 model_settings 时干脆不写这个参数，保持 SDK 的默认行为不变
        **({"model_settings": model_settings} if model_settings is not None else {}),
        tools=[get_current_time, *PLAN_TOOLS],
    )
