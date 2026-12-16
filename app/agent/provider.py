"""Provider：把「用户请求」翻译成「工具调用」。

两种模式：
- mock：确定性解析命令，测试和 CI 用，不联网、不花钱。
- llm：调用 OpenAI 兼容接口（默认 DeepSeek），用于真实演示。
"""

import json  # 解析模型返回的参数 JSON。
import os  # 读环境变量。
from dataclasses import dataclass
from typing import Any

import httpx  # httpx：HTTP 客户端，用来调模型接口。比 requests 更现代，支持同步和异步。
from dotenv import load_dotenv  # 从 .env 文件读环境变量。

load_dotenv()  # 读取项目根的 .env（存在的话），不覆盖已设置的环境变量

DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"

SYSTEM_PROMPT = (
    "你是售后助手，必须调用提供的工具来完成任务，不要编造订单信息。"
    "写操作 create_ticket / create_refund 必须提供 idempotency_key："
    "同一笔请求用同一个键，新请求用新的键。"
)

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_order",
            "description": "按订单号查询订单的状态和金额",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_no": {"type": "string", "description": "订单号，如 order-001"},
                },
                "required": ["order_no"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate_refund_amount",
            "description": "计算某个订单最多可退多少钱（单位：分）",
            "parameters": {
                "type": "object",
                "properties": {"order_no": {"type": "string", "description": "订单号"}},
                "required": ["order_no"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_ticket",
            "description": "为订单创建一个售后工单",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_no": {"type": "string"},
                    "reason": {"type": "string", "description": "工单原因"},
                    "idempotency_key": {
                        "type": "string",
                        "description": "幂等键，同一请求用同一个值",
                    },
                },
                "required": ["order_no", "reason", "idempotency_key"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_refund",
            "description": "为订单创建退款，金额单位是分",
            "parameters": {
                "type": "object",
                "properties": {
                    "order_no": {"type": "string"},
                    "amount_cents": {"type": "integer", "description": "退款金额，单位分"},
                    "idempotency_key": {
                        "type": "string",
                        "description": "幂等键，同一请求用同一个值",
                    },
                },
                "required": ["order_no", "amount_cents", "idempotency_key"],
            },
        },
    },
]


class ProviderError(RuntimeError):
    """Provider 没能给出合法的工具调用。"""


@dataclass
class ToolCall:
    """一次工具调用的决定：调谁、传什么。"""

    tool_name: str
    tool_args: dict[str, Any]


class MockProvider:
    """确定性的「模型」：只看第一个词决定调哪个工具。"""

    def plan(self, user_request: str) -> ToolCall:
        tokens = user_request.strip().split()
        if not tokens:
            raise ValueError("请求为空")

        name, rest = tokens[0], tokens[1:]

        if name == "get_order" and len(rest) == 1:
            return ToolCall(name, {"order_no": rest[0]})
        if name == "calculate_refund_amount" and len(rest) == 1:
            return ToolCall(name, {"order_no": rest[0]})
        if name == "create_ticket" and len(rest) == 3:
            return ToolCall(
                name,
                {"order_no": rest[0], "reason": rest[1], "idempotency_key": rest[2]},
            )
        if name == "create_refund" and len(rest) == 3:
            return ToolCall(
                name,
                {
                    "order_no": rest[0],
                    "amount_cents": int(rest[1]),
                    "idempotency_key": rest[2],
                },
            )
        raise ValueError(f"无法解析的请求: {user_request!r}")


class LLMProvider:
    """真实模型：通过 OpenAI 兼容接口让模型选择工具。"""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        model: str | None = None,
        client: httpx.Client | None = None,
    ) -> None:
        self.api_key = api_key or os.environ.get("DEEPSEEK_API_KEY", "")
        if not self.api_key:
            raise ProviderError("缺少 DEEPSEEK_API_KEY，请在 .env 里配置")
        self.base_url = (
            base_url or os.environ.get("DEEPSEEK_BASE_URL") or DEEPSEEK_BASE_URL
        ).rstrip("/")
        self.model = model or os.environ.get("AGENT_MODEL") or DEFAULT_MODEL
        self._client = client or httpx.Client(timeout=30.0)

    def plan(self, user_request: str) -> ToolCall:
        try:
            data = self._chat(user_request)
        except httpx.HTTPError as exc:
            raise ProviderError(f"模型请求失败: {exc}") from exc
        return self._parse(data)

    def _chat(self, user_request: str) -> dict[str, Any]:
        response = self._client.post(  # 发请求
            f"{self.base_url}/chat/completions",  # 请求地址
            headers={"Authorization": f"Bearer {self.api_key}"},  # 请求头
            json={  # 请求体
                "model": self.model,
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": user_request},
                ],
                "tools": TOOL_SCHEMAS,
                "tool_choice": "auto",  # 让模型自己决定“调不调工具、调哪个”用 "auto"，模型自己判断。
                "temperature": 0,  # 温度设为 0，让模型输出尽可能确定。温度高：输出随机、多样。温度 0：每次尽量给同一个答案。
            },
        )
        response.raise_for_status()  # 检查响应状态
        return response.json()  # 把响应体解析成 Python 字典。

    @staticmethod  # @staticmethod 表示不需要 self，只依赖传入的 data
    def _parse(data: dict[str, Any]) -> ToolCall:  # 从响应解析出 ToolCall
        try:
            message = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("模型返回结构异常") from exc

        tool_calls = message.get("tool_calls") or []
        if not tool_calls:
            raise ProviderError(f"模型没有选择任何工具: {message.get('content')!r}")

        function = tool_calls[0].get("function") or {}
        name = function.get("name")
        if not name:
            raise ProviderError("模型返回的工具名缺失")

        raw_args = function.get("arguments") or "{}"  # 解析参数 JSON
        try:
            args = json.loads(raw_args)
        except json.JSONDecodeError as exc:
            raise ProviderError(f"模型给出的参数不是合法 JSON: {raw_args!r}") from exc
        if not isinstance(args, dict):
            raise ProviderError("模型给出的参数不是 JSON 对象")
        return ToolCall(name, args)


def get_provider() -> MockProvider | LLMProvider:
    """按环境变量选 Provider。默认 mock，保证没有密钥也能跑完所有测试。"""
    mode = os.environ.get("AGENT_MODEL_MODE", "mock").lower()
    if mode == "mock":
        return MockProvider()
    if mode == "llm":
        return LLMProvider()
    raise ProviderError(f"未知的模型模式: {mode!r}（可用: mock / llm）")
