"""Web 外壳（app/）。

规矩：这里只允许「从上往下」调用内核 resumaster/，内核绝不反向依赖 app/。
所以命令行版 `uv run python main.py` 永远能独立跑，不受 Web 外壳影响。
"""
