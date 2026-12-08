"""自我认知工具：让大模型准确知道自己实际运行在哪个模型上。

为什么要单独做这个工具？
1. 模型自身的"自我介绍"来自训练数据里的印象，经常是错的或过期的
   （比如实际跑的是 M3.1-Flash，但它可能自称别的版本）；
2. 项目随时可能通过 .env 换模型（LLM_* / MINIMAX_*），模型自己无从得知；
3. 所以凡是"你是什么模型"这类身份问题，都不能靠模型自述，
   必须读取配置中心（config.py）在运行时真正生效的值再回答。

注意：本工具绝不返回 API Key，只返回模型名和接口地址。
"""

from resumaster.config import get_settings
from agents import function_tool


@function_tool(strict_mode=False)
def get_model_info() -> dict[str, str]:
    """查询当前 Agent 实际使用的 LLM 模型名称和 API 接口地址（读取运行时配置中心的真实值）。

    当用户询问“你是什么模型”“基于什么模型运行”“你用的哪家模型”等身份/配置问题时，
    必须先调用本工具，并以工具返回的结果为准作答，禁止凭训练记忆猜测或编造版本号。
    """
    settings = get_settings()
    return {
        "model": settings.llm_model,
        "base_url": settings.llm_base_url,
    }
