"""时间感知工具：让大模型知道“今天是几月几号、星期几”。

为什么要单独做这个工具？
大模型的知识是训练时定格的，它本身不知道此刻的真实日期和时间。
涉及“这周学习计划”“明天面试”“倒计时还有几天”时，必须先查真实时间。
"""

from datetime import datetime

from agents import function_tool

_WEEKDAYS = ("星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日")


@function_tool(strict_mode=False)
def get_current_time() -> dict[str, str]:
    """获取本机当前的真实日期、时间和星期几。涉及“今天、明天、本周、截止日期”时优先调用。"""
    now = datetime.now()
    return {
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M:%S"),
        "weekday": _WEEKDAYS[now.weekday()],
    }
