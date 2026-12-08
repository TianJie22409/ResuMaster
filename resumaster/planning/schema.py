"""任务计划的结构化数据模型（用 Pydantic 定义）。

为什么要定义数据模型，而不是只让大模型输出纯文本？
1. 结构固定：每一步都有编号、标题、状态和完成备注，程序和人都一目了然；
2. 自动校验：status 只能是四种合法状态之一，防止模型乱写导致状态混乱；
3. 方便展示和持久化：既能存成 JSON，又能直接渲染成终端进度看板。
"""

from typing import Literal

from pydantic import BaseModel, Field

StepStatus = Literal["pending", "in_progress", "done", "skipped"]

_STATUS_ICONS: dict[str, str] = {
    "pending": "[ ]",
    "in_progress": "[>]",
    "done": "[x]",
    "skipped": "[-]",
}


class PlanStep(BaseModel):
    """任务计划里的单个步骤。"""

    step_id: int = Field(description="步骤编号，从 1 开始")
    title: str = Field(description="这一步要做的具体事情")
    status: StepStatus = Field(default="pending", description="当前状态")
    result_note: str = Field(default="", description="完成或推进后的结果备注")


class TaskPlan(BaseModel):
    """一份完整的结构化任务计划。"""

    plan_id: str = Field(description="计划唯一编号")
    goal: str = Field(description="这份计划要达成的最终目标")
    created_at: str = Field(description="创建时间")
    steps: list[PlanStep] = Field(default_factory=list, description="按顺序排列的执行步骤")

    def progress_summary(self) -> str:
        total = len(self.steps)
        done = sum(1 for step in self.steps if step.status == "done")
        return f"{done}/{total} 已完成"


def format_plan(plan: TaskPlan) -> str:
    """把结构化计划渲染成终端易读的进度看板。"""
    lines = [
        f"计划 [{plan.plan_id}]：{plan.goal}",
        f"创建时间：{plan.created_at} | 进度：{plan.progress_summary()}",
    ]
    for step in plan.steps:
        icon = _STATUS_ICONS.get(step.status, "[ ]")
        note = f"  --> {step.result_note}" if step.result_note else ""
        lines.append(f"  {icon} {step.step_id}. {step.title}{note}")
    return "\n".join(lines)
