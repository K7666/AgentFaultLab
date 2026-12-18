"""Provider：把「对话消息」翻译成「模型下一步的决定」。

两种模式：
- mock：确定性解析命令，测试和 CI 用，不联网、不花钱。
- llm：调用 OpenAI 兼容接口（默认 DeepSeek），用于真实演示。
"""

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any

import httpx
from dotenv import load_dotenv

from app.memory import MEMORY_KINDS

load_dotenv()  # 读取项目根的 .env（存在的话），不覆盖已设置的环境变量

DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEFAULT_MODEL = "deepseek-chat"

SYSTEM_PROMPT = (
    "你是售后助手。你可以调用提供的工具来完成任务。"
    "先调用工具获取信息，拿到工具结果后再决定："
    "如果还需要别的信息就继续调用工具，如果已经够了就用中文直接回答用户。"
    "不要编造订单信息。"
    "写操作 create_ticket / create_refund 必须提供 idempotency_key："
    "同一笔业务请求用同一个键，新请求用新的键；"
    "如果写操作报「结果未知」而重试，必须沿用原幂等键。"
)

MEMORY_EXTRACTION_PROMPT = (
    "你是记忆提取器。阅读下面的对话，提取出脱离当前对话后仍然长期成立、"
    "并且对售后服务有帮助的信息。只输出一个 JSON 数组；每个元素形如 "
    '{"kind": "preference", "content": "..."}。'
    "kind 只能取以下之一："
    "profile（客户身份/等级等长期画像）、"
    "preference（沟通或服务偏好）、"
    "issue（尚未解决或反复出现的问题）、"
    "commitment（已经向用户做出的承诺）、"
    "constraint（必须遵守的限制）、"
    "fact（其他长期事实）。"
    "不要记录一次性的订单查询结果、订单状态、退款金额或工具调用细节。"
    "没有可提取的内容就输出 []。"
)

SUMMARY_PROMPT = (
    "请把下面的对话压缩成简洁的中文摘要，保留用户目标、已经确认的关键订单号、"
    "用户偏好和未完成事项。不要编造内容，直接输出摘要正文。"
)

TOOL_SCHEMAS: list[dict[str, Any]] = [  # 四个工具的 OpenAI 格式 schema。（工具清单）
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


def _format_transcript(messages: list[dict[str, Any]]) -> str:
    """把对话压成给“记忆提取/摘要”用的文字；跳过工具原始 JSON。"""
    lines: list[str] = []
    for message in messages:
        role = message.get("role")
        content = str(message.get("content") or "").strip()
        if not content:
            continue
        if role == "user":
            lines.append(f"用户：{content}")
        elif role == "assistant":
            lines.append(f"助手：{content}")
        elif role == "system":
            lines.append(f"摘要：{content}")
    return "\n".join(lines)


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

    _PREFERENCE_HINTS = (
        "我喜欢",
        "我偏好",
        "我习惯",
        "我平时",
        "我默认",
        "以后都",
        "我倾向于",
    )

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

    def extract_memories(self, messages: list[dict[str, Any]]) -> list[dict[str, str]]:
        """mock 的自动记忆提取：用关键词从用户句子里抽业务相关的长期事实。"""
        facts: list[dict[str, str]] = []
        for message in messages:
            if message.get("role") != "user":
                continue
            text = str(message.get("content") or "")
            for sentence in re.split(r"[。！？!?\n]", text):
                sentence = sentence.strip()
                if not sentence:
                    continue
                if any(hint in sentence for hint in self._PREFERENCE_HINTS):
                    facts.append({"kind": "preference", "content": sentence})
                elif "VIP" in sentence.upper() or "会员" in sentence:
                    facts.append({"kind": "profile", "content": sentence})
                elif "工单" in sentence and any(
                    word in sentence for word in ("没处理", "还没解决", "着急")
                ):
                    facts.append({"kind": "issue", "content": sentence})
        seen: set[tuple[str, str]] = set()
        result: list[dict[str, str]] = []
        for fact in facts:
            key = (fact["kind"], fact["content"])
            if key not in seen:
                seen.add(key)
                result.append(fact)
        return result

    def summarize(self, messages: list[dict[str, Any]]) -> str:
        """mock 的摘要：把历史对话的用户/助手文字拼短。"""
        parts: list[str] = []
        for message in messages:
            role = message.get("role")
            text = str(message.get("content") or "").strip()
            if not text:
                continue
            if role == "user":
                parts.append(f"用户：{text}")
            elif role == "assistant":
                parts.append(f"助手：{text}")
            elif role == "system":
                parts.append(f"摘要：{text}")
        joined = "；".join(parts)
        return joined[:600] if joined else "（无历史内容）"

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

    def extract_memories(self, messages: list[dict[str, Any]]) -> list[dict[str, str]]:
        """自动从对话中提取长期成立的事实（第二次模型调用）。"""
        transcript = _format_transcript(messages)
        if not transcript.strip():
            return []
        content = self._chat_text(
            [
                {"role": "system", "content": MEMORY_EXTRACTION_PROMPT},
                {"role": "user", "content": transcript},
            ]
        )
        return self._parse_memory_list(content)

    def summarize(self, messages: list[dict[str, Any]]) -> str:
        """把旧对话压缩成摘要（长对话滚动压缩用）。"""
        transcript = _format_transcript(messages)
        if not transcript.strip():
            return "（无历史内容）"
        content = self._chat_text(
            [
                {"role": "system", "content": SUMMARY_PROMPT},
                {"role": "user", "content": transcript},
            ]
        ).strip()
        if not content:
            raise ProviderError("模型返回了空摘要")
        return content

    def _chat_text(self, messages: list[dict[str, Any]]) -> str:
        try:
            response = self._client.post(
                f"{self.base_url}/chat/completions",
                headers={"Authorization": f"Bearer {self.api_key}"},
                json={
                    "model": self.model,
                    "messages": messages,
                    "temperature": 0,
                },
            )
            response.raise_for_status()
            data = response.json()
        except httpx.HTTPError as exc:
            raise ProviderError(f"模型请求失败: {exc}") from exc
        try:
            return data["choices"][0]["message"].get("content") or ""
        except (KeyError, IndexError, TypeError) as exc:
            raise ProviderError("模型返回结构异常") from exc

    @staticmethod
    def _parse_memory_list(text: str) -> list[dict[str, str]]:
        cleaned = text.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`").strip()
            if cleaned.lower().startswith("json"):
                cleaned = cleaned[4:].strip()
        start = cleaned.find("[")
        end = cleaned.rfind("]")
        if start == -1 or end == -1 or end < start:
            raise ProviderError(f"记忆提取结果不是 JSON 数组: {text!r}")
        try:
            items = json.loads(cleaned[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ProviderError(f"记忆提取结果不是合法 JSON: {text!r}") from exc
        if not isinstance(items, list):
            raise ProviderError("记忆提取结果不是数组")

        facts: list[dict[str, str]] = []
        seen: set[tuple[str, str]] = set()
        for item in items:
            if isinstance(item, dict):
                kind = str(item.get("kind") or "fact").strip()
                content = str(item.get("content") or "").strip()
            else:
                kind = "fact"
                content = str(item).strip()
            if not content:
                continue
            if kind not in MEMORY_KINDS:
                kind = "fact"
            key = (kind, content)
            if key not in seen:
                seen.add(key)
                facts.append({"kind": kind, "content": content})
        return facts


def get_provider() -> MockProvider | LLMProvider:
    """按环境变量选 Provider。默认 mock，保证没有密钥也能跑完所有测试。"""
    mode = os.environ.get("AGENT_MODEL_MODE", "mock").lower()
    if mode == "mock":
        return MockProvider()
    if mode == "llm":
        return LLMProvider()
    raise ProviderError(f"未知的模型模式: {mode!r}（可用: mock / llm）")
