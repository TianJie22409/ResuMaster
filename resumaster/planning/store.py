"""任务计划的本地持久化存储（存到 ResuMaster/data/plans.json）。

把“数据读写”单独拆成 store.py 的好处：
- Agent 的工具可以调用它来读写计划；
- main.py 里的 /plan 快捷指令也可以直接调用它展示进度，不需要再去花钱问大模型。
"""

import json
import threading
from pathlib import Path

from resumaster.config import get_settings
from resumaster.planning.schema import TaskPlan

# 线程锁：当大模型并行调用多个修改计划的工具时，保证“读-改-写”按顺序排队，防止互相覆盖
PLAN_STORE_LOCK = threading.Lock()


def _plans_file() -> Path:
    data_dir = get_settings().data_dir
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / "plans.json"


def load_all_plans() -> list[TaskPlan]:
    """读取全部历史计划。"""
    path = _plans_file()
    if not path.exists():
        return []
    raw_list = json.loads(path.read_text(encoding="utf-8"))
    return [TaskPlan.model_validate(item) for item in raw_list]


def save_all_plans(plans: list[TaskPlan]) -> None:
    """把计划列表写回本地 JSON 文件。"""
    path = _plans_file()
    data = [plan.model_dump() for plan in plans]
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def get_latest_plan() -> TaskPlan | None:
    """获取当前正在执行的最新一份计划。"""
    plans = load_all_plans()
    return plans[-1] if plans else None


def save_plan(plan: TaskPlan) -> TaskPlan:
    """新增或更新一份计划（按 plan_id 匹配）。"""
    plans = load_all_plans()
    for idx, existing in enumerate(plans):
        if existing.plan_id == plan.plan_id:
            plans[idx] = plan
            save_all_plans(plans)
            return plan
    plans.append(plan)
    save_all_plans(plans)
    return plan
