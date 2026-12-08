"""多智能体团队定义包。"""

from resumaster.agents.coach import create_coach_agent
from resumaster.agents.coordinator import create_team
from resumaster.agents.executor import create_executor_agent
from resumaster.agents.feishu import create_feishu_agent
from resumaster.agents.planner import create_planner_agent

__all__ = [
    "create_coach_agent",
    "create_executor_agent",
    "create_feishu_agent",
    "create_planner_agent",
    "create_team",
]
