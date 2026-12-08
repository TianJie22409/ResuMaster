"""任务规划工具集（PLAN_TOOLS）。

实现了生产级 Agent 常用的「Plan-and-Execute + Dynamic Re-planning」机制：
1. create_plan      ：接到复杂需求时，先把大目标拆成有序步骤并落盘；
2. get_current_plan ：随时抬头看进度板，知道自己做到了哪一步；
3. update_plan_step ：每推进或完成一步，就实时更新状态与产出备注；
4. revise_plan      ：遇到新情况或用户改主意时，动态增删步骤（重规划）。
"""

from datetime import datetime
from typing import Any

from agents import function_tool

from resumaster.planning.schema import PlanStep, TaskPlan, format_plan
from resumaster.planning.store import PLAN_STORE_LOCK, get_latest_plan, load_all_plans, save_plan

_VALID_STATUSES = {"pending", "in_progress", "done", "skipped"}


@function_tool(strict_mode=False)
def create_plan(goal: str, steps: list[str]) -> dict[str, Any]:
    """为一个复杂或分阶段的目标创建结构化任务计划，并保存到本地。

    Args:
        goal: 这份计划要达成的总目标，例如“3天准备AI Agent实习一面”。
        steps: 按先后顺序排列的具体执行步骤列表，建议 3 到 7 条，每条简洁可执行。
    """
    cleaned_steps = [step.strip() for step in steps if step.strip()]
    if not cleaned_steps:
        return {"error": "steps 不能为空，请至少提供 1 个具体步骤"}

    with PLAN_STORE_LOCK:
        existing = load_all_plans()
        plan = TaskPlan(
            plan_id=f"plan_{len(existing) + 1}",
            goal=goal.strip(),
            created_at=datetime.now().strftime("%Y-%m-%d %H:%M"),
            steps=[PlanStep(step_id=i, title=title) for i, title in enumerate(cleaned_steps, start=1)],
        )
        save_plan(plan)
    return {
        "message": "任务计划已创建",
        "plan": plan.model_dump(),
        "board": format_plan(plan),
    }


@function_tool(strict_mode=False)
def get_current_plan() -> dict[str, Any]:
    """查看当前最新的任务计划以及每一步的完成进度。"""
    with PLAN_STORE_LOCK:
        plan = get_latest_plan()
    if plan is None:
        return {"message": "当前还没有创建任何任务计划"}
    return {
        "plan": plan.model_dump(),
        "board": format_plan(plan),
    }


@function_tool(strict_mode=False)
def update_plan_step(step_id: int, status: str, result_note: str = "") -> dict[str, Any]:
    """更新当前任务计划中某一步的执行状态与产出备注。

    Args:
        step_id: 步骤编号（从 1 开始，整数）。
        status: 新状态，必须是 "pending"、"in_progress"、"done" 或 "skipped" 之一。
        result_note: 可选，记录这一步的简短产出（如“已写入2条待办”或“已存笔记《XX》”）。
    """
    if status not in _VALID_STATUSES:
        return {"error": f"非法状态 {status}，只能是 {sorted(_VALID_STATUSES)} 之一"}

    with PLAN_STORE_LOCK:
        plan = get_latest_plan()
        if plan is None:
            return {"error": "当前没有活跃的任务计划，请先调用 create_plan"}

        for step in plan.steps:
            if step.step_id == step_id:
                step.status = status  # type: ignore[assignment]
                if result_note.strip():
                    step.result_note = result_note.strip()
                save_plan(plan)
                return {
                    "message": f"步骤 {step_id} 已更新为 {status}",
                    "progress": plan.progress_summary(),
                    "board": format_plan(plan),
                }

        return {"error": f"计划 {plan.plan_id} 中没有找到步骤编号 {step_id}"}


@function_tool(strict_mode=False)
def revise_plan(
    add_steps: list[str] | None = None,
    remove_step_ids: list[int] | None = None,
) -> dict[str, Any]:
    """动态调整当前任务计划（Re-planning）：追加新步骤或移除多余步骤。

    Args:
        add_steps: 可选，要追加到计划末尾的新步骤标题列表。
        remove_step_ids: 可选，要从计划中移除的步骤编号列表。
    """
    with PLAN_STORE_LOCK:
        plan = get_latest_plan()
        if plan is None:
            return {"error": "当前没有活跃的任务计划，请先调用 create_plan"}

        if remove_step_ids:
            remove_set = set(remove_step_ids)
            plan.steps = [step for step in plan.steps if step.step_id not in remove_set]

        if add_steps:
            next_id = max((step.step_id for step in plan.steps), default=0) + 1
            for title in add_steps:
                cleaned = title.strip()
                if cleaned:
                    plan.steps.append(PlanStep(step_id=next_id, title=cleaned))
                    next_id += 1

        save_plan(plan)
    return {
        "message": "任务计划已动态调整",
        "progress": plan.progress_summary(),
        "board": format_plan(plan),
    }


PLAN_TOOLS = [create_plan, get_current_plan, update_plan_step, revise_plan]
