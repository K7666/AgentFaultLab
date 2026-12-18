"""Provider：把「对话消息」翻译成「模型下一步的决定」。

两种模式：
- mock：确定性解析命令，测试和 CI 用，不联网、不花钱。
- llm：调用 OpenAI 兼容接口（默认 DeepSeek），用于真实演示。
"""

import json
import os
from dataclasses import dataclass, field
from typing import Any

import httpx
from dotenv import load_dotenv

load_dotenv()  # 读取项目根的 .env（存在的话），不覆盖已设置的环境变量

DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"

SYSTEM_PROMPT = (
    "你是售后助手。你可以调用提供的工具来完成任务。"
    "先调用工具获取信息，拿到工具结果后再决定："
    "如果还需要别的信息就继续调用工具，如果已经够了就用中文直接回答用户。"
    "不要编造订单信息。"
    "如果用户让你记住某个事实或偏好，调用 save_memory 工具，以后每次对话都会参考。"
    "写操作 create_ticket / create_refund 必须提供 idempotency_key："
    "同一笔业务请求用同一个键，新请求用新的键；"
    "如果写操作报「结果未知」而重试，必须沿用原幂等键。"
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
    {
        "type": "function",
        "function": {
            "name": "save_memory",
            "description": "记住用户的长期事实或偏好，以后每次对话都会参考",
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {"type": "string", "description": "要记住的内容"},
                },
                "required": ["content"],
            },
        },
    },
]


class ProviderError(RuntimeError):
    """Provider 没能给出合法的模型决定。"""


@dataclass
class ToolCall:
    """模型要求的一次工具调用。"""

    tool_name: str
    tool_args: dict[str, Any]
    id: str = ""  # 模型给这次调用的编号；用来把工具结果对回请求


@dataclass
class ModelReply:
    """模型一轮的回应：要么回答用户，要么要求调用工具。"""

    content: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)


class MockProvider:
    """确定性的「模型」：第一轮按命令解析工具，看到工具结果后给固定答复。"""

    def decide(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> ModelReply:
        """看完整对话，返回下一步决定。"""
        if not messages:
            raise ValueError("messages 不能为空")

        last_user_index = next(
            (
                index
                for index in range(len(messages) - 1, -1, -1)
                if messages[index].get("role") == "user"
            ),
            None,
        )
        if last_user_index is None:
            raise ValueError("对话里没有 user 消息")

        tool_messages = [
            message for message in messages[last_user_index + 1 :] if message.get("role") == "tool"
        ]
        if tool_messages:
            return ModelReply(content=self._answer_from_tool(tool_messages[-1]))

        user_text = str(messages[last_user_index].get("content", ""))
        return ModelReply(tool_calls=[self._parse_command(user_text)])

    @staticmethod
    def _answer_from_tool(tool_message: dict[str, Any]) -> str:
        """mock 的最终回答：把最后一条工具结果拼成一句话。"""
        try:
            payload = json.loads(tool_message.get("content") or "{}")
        except json.JSONDecodeError:
            return "任务完成。"
        if not isinstance(payload, dict):
            return "任务完成。"
        if "error" in payload:
            return f"任务失败：{payload['error']}"
        if payload.get("degraded"):
            return f"服务暂时不可用：{payload.get('reason', '')}"
        if "refund_no" in payload:
            return f"退款成功：{payload['refund_no']}"
        if "ticket_no" in payload:
            return f"工单已创建：{payload['ticket_no']}"
        if "order_no" in payload and "total_cents" in payload:
            return (
                f"订单 {payload['order_no']} 状态 {payload['status']}，"
                f"金额 {payload['total_cents']} 分"
            )
        saved = payload.get("result")
        if isinstance(saved, dict) and saved.get("saved"):
            return f"已记住：{saved.get('content', '')}"
        if "result" in payload:
            return f"计算结果：{payload['result']}"
        return "任务完成。"

    @staticmethod
    def _parse_command(user_request: str) -> ToolCall:
        tokens = user_request.strip().split()
        if not tokens:
            raise ValueError("请求为空")

        name, rest = tokens[0], tokens[1:]
        call_id = "mock-call-1"

        if name == "get_order" and len(rest) == 1:
            return ToolCall(name, {"order_no": rest[0]}, call_id)
        if name == "calculate_refund_amount" and len(rest) == 1:
            return ToolCall(name, {"order_no": rest[0]}, call_id)
        if name == "create_ticket" and len(rest) == 3:
            return ToolCall(
                name,
                {"order_no": rest[0], "reason": rest[1], "idempotency_key": rest[2]},
                call_id,
            )
        if name == "create_refund" and len(rest) == 3:
            return ToolCall(
                name,
                {
                    "order_no": rest[0],
                    "amount_cents": int(rest[1]),
                    "idempotency_key": rest[2],
                },
                call_id,
            )
        if name == "save_memory" and rest:
            return ToolCall(name, {"content": " ".join(rest)}, call_id)
        raise ValueError(f"无法解析的请求: {user_request!r}")


class LLMProvider:
    """真实模型：通过 OpenAI 兼容接口让模型在多轮对话里决定下一步。"""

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

    def decide(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> ModelReply:
        """把完整对话发给模型，拿回它的下一步决定。"""
        try:
            data = self._chat_messages(messages, tools)
        except httpx.HTTPError as exc:
            raise ProviderError(f"模型请求失败: {exc}") from exc
        return self._parse_reply(data)

    def _chat_messages(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> dict[str, Any]:
        response = self._client.post(
            f"{self.base_url}/chat/completions",
            headers={"Authorization": f"Bearer {self.api_key}"},
            json={
                "model": self.model,
                "messages": messages,
                "tools": tools,
                "tool_choice": "auto",
                "temperature": 0,
            },
        )
        response.raise_for_status()
        return response.json()

    @staticmethod
    def _parse_reply(data: dict[str, Any]) -> ModelReply:
        try:
            message = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("模型返回结构异常") from exc

        calls: list[ToolCall] = []
        for index, raw in enumerate(message.get("tool_calls") or []):
            function = raw.get("function") or {}
            name = function.get("name")
            if not name:
                raise ProviderError("模型返回的工具名缺失")
            raw_args = function.get("arguments") or "{}"
            try:
                args = json.loads(raw_args)
            except json.JSONDecodeError as exc:
                raise ProviderError(f"模型给出的参数不是合法 JSON: {raw_args!r}") from exc
            if not isinstance(args, dict):
                raise ProviderError("模型给出的参数不是 JSON 对象")
            calls.append(
                ToolCall(
                    name,
                    args,
                    id=raw.get("id") or f"call-{index + 1}",
                )
            )

        content = message.get("content") or ""
        if not calls and not content.strip():
            raise ProviderError("模型既没有调用工具也没有回答")
        return ModelReply(content=content, tool_calls=calls)


def get_provider() -> MockProvider | LLMProvider:
    """按环境变量选 Provider。默认 mock，保证没有密钥也能跑完所有测试。"""
    mode = os.environ.get("AGENT_MODEL_MODE", "mock").lower()
    if mode == "mock":
        return MockProvider()
    if mode == "llm":
        return LLMProvider()
    raise ProviderError(f"未知的模型模式: {mode!r}（可用: mock / llm）")
