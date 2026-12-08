"""大模型接入层。

职责很单纯：
1. 从 config.py 拿到 base_url、api_key、model 名字；
2. 组装成一个 OpenAI Agents SDK 能直接使用的模型对象（OpenAIChatCompletionsModel）；
3. 关闭默认的 OpenAI 官方链路追踪（tracing），因为我们使用的是 OpenAI 兼容的第三方模型服务，
   如果不关闭，SDK 会尝试往 OpenAI 官方服务器传日志并报出缺少 OPENAI_API_KEY 的警告。

新增（Web 外壳需要）：create_model 可以被传入 protocol / base_url / api_key / model 覆盖默认配置。
不传任何参数时行为和以前完全一样，命令行版本不受影响。
"""

from agents import OpenAIChatCompletionsModel, OpenAIResponsesModel, set_tracing_disabled
from openai import AsyncOpenAI

from resumaster.config import get_settings

# 使用第三方兼容接口（如 MiniMax / 硅基流动 / DeepSeek）时，关闭 OpenAI 官方云端 tracing
set_tracing_disabled(True)

# 两种协议：
#   chat_completions —— 通用 Chat Completions 接口（国产/第三方模型基本都兼容，默认走这个）
#   responses        —— OpenAI 官方 Responses 接口（只有官方或明确支持的网关能用）
PROTOCOLS = ("chat_completions", "responses")


def create_model(
    *,
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    protocol: str | None = None,
) -> OpenAIChatCompletionsModel | OpenAIResponsesModel:
    """创建一个可交给 Agent 使用的大模型对象。

    默认自动读取配置中心（config.py）的值；
    以后如果某个子智能体想单独换一个更便宜或更强的模型，也可以在这里传参覆盖。

    protocol 用来选协议：不传（或 chat_completions）走通用的 Chat Completions，
    传 "responses" 则走 OpenAI 官方 Responses 接口。
    """
    settings = get_settings()
    client = AsyncOpenAI(
        base_url=base_url or settings.llm_base_url,
        api_key=api_key or settings.llm_api_key,
    )
    model_name = model or settings.llm_model

    if protocol == "responses":
        return OpenAIResponsesModel(model=model_name, openai_client=client)

    # 为什么用 OpenAIChatCompletionsModel 而不是直接传模型名字符串？
    # 因为 OpenAI Agents SDK 默认走 OpenAI 较新的 Responses API，
    # 而大多数第三方/国产模型目前兼容的是通用的 Chat Completions API。
    return OpenAIChatCompletionsModel(
        model=model_name,
        openai_client=client,
    )
