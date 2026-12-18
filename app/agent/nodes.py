"""Agent 图节点：模型决策、工具执行。"""

import json
import logging
import time
from typing import Any

from app.agent.provider import TOOL_SCHEMAS, ModelReply, ProviderError, get_provider
from app.agent.state import AgentState
from app.errors import RETRYABLE_ERROR_TYPES
from app.memory import MEMORY_KIND_LABELS, search_memories

logger = logging.getLogger(__name__)

DEGRADABLE_ERROR_TYPES = frozenset({"RetryableToolError", "CircuitOpenError"})
READ_ONLY_TOOLS = frozenset({"get_order", "calculate_refund_amount"})


def backoff_delay(attempt: int, base_delay: float, max_delay: float) -> float:
    """第 attempt 次重试前应该等多久：指数增长，但封顶。"""
    return min(base_delay * (2 ** (attempt - 1)), max_delay)


def _assistant_message(reply: ModelReply) -> dict[str, Any]:
    """把模型的决定转成 OpenAI 格式的 assistant 消息。"""
    message: dict[str, Any] = {"role": "assistant", "content": reply.content or ""}
    if reply.tool_calls:
        message["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.tool_name,
                    "arguments": json.dumps(call.tool_args, ensure_ascii=False),
                },
            }
            for call in reply.tool_calls
        ]
    return message


def _tool_message(tool_call: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """把工具执行结果转成 OpenAI 格式的 tool 消息。"""
    return {
        "role": "tool",
        "tool_call_id": tool_call["id"],
        "name": tool_call["function"]["name"],
        "content": json.dumps(payload, ensure_ascii=False),
    }


def _with_memories(
    messages: list[dict[str, Any]], user_id: str = "default"
) -> list[dict[str, Any]]:
    """按当前用户问题检索该用户的长期记忆，临时拼进 system 消息（不写回 state）。"""
    query = ""
    for message in reversed(messages):
        if message.get("role") == "user":
            query = str(message.get("content") or "")
            break
    if not query:
        return messages

    try:
        matches = search_memories(query, user_id=user_id, limit=3)
    except Exception:  # noqa: BLE001 - 检索失败时按“没有命中”处理，不影响回答
        logger.warning("检索长期记忆失败，本轮不注入记忆", exc_info=True)
        return messages
    if not matches:
        return messages

    patched = [dict(message) for message in messages]
    block = "与本次问题可能相关的长期记忆：\n" + "\n".join(
        f"- [{MEMORY_KIND_LABELS.get(match['kind'], match['kind'])}] {match['content']}"
        for match in matches
    )
    for message in patched:
        if message.get("role") == "system":
            message["content"] = f"{message.get('content', '')}\n\n{block}"
            break
    else:
        patched.insert(0, {"role": "system", "content": block})
    return patched


def _final_status(state: AgentState) -> str:
    if state["degraded"]:
        return "degraded"
    if state["has_tool_success"]:
        return "succeeded"
    if state["has_tool_failure"]:
        return "failed"
    return "failed"


def make_call_model(provider=None, max_steps: int = 6):
    """模型节点：让模型看着完整对话，决定「调工具」还是「回答」。"""

    def call_model(state: AgentState) -> dict[str, Any]:
        if state["step_count"] >= max_steps:
            message = f"已达到最大步数 {max_steps}，任务未完成。"
            return {
                "messages": state["messages"] + [{"role": "assistant", "content": message}],
                "final_answer": message,
                "status": "failed",
                "error_type": "MaxStepsError",
                "error_message": f"超过最大模型轮数 {max_steps}",
            }

        active_provider = provider if provider is not None else get_provider()
        try:
            reply = active_provider.decide(
                _with_memories(state["messages"], state.get("user_id", "default")),
                TOOL_SCHEMAS,
            )
        except (ProviderError, ValueError) as exc:
            return {
                "final_answer": f"无法理解请求：{exc}",
                "status": "failed",
                "error_type": "NonRetryableToolError",
                "error_message": str(exc),
            }

        messages = list(state["messages"])
        messages.append(_assistant_message(reply))

        if reply.tool_calls:
            return {
                "messages": messages,
                "step_count": state["step_count"] + 1,
            }

        status = _final_status(state)
        patch: dict[str, Any] = {
            "messages": messages,
            "final_answer": reply.content,
            "status": status,
        }
        if status == "degraded":
            patch["error_type"] = None
            patch["error_message"] = None
        elif status == "failed" and state["error_type"] is None:
            patch["error_type"] = "NoToolCallError"
            patch["error_message"] = "模型没有调用任何工具"
        return patch

    return call_model


def make_execute_tools(
    executor,
    recorder=None,
    max_retries: int = 0,
    base_delay: float = 0.1,
    max_delay: float = 2.0,
    allow_degrade: bool = False,
):
    """工具节点：执行模型要求的工具调用，并把结果写回对话。

    重试/退避在工具层完成：模型看到的是一次调用的最终结果，
    不用自己处理「第几次失败」这种底层细节。
    """

    def execute_tools(state: AgentState) -> dict[str, Any]:
        raw_calls = state["messages"][-1].get("tool_calls") or []

        messages = list(state["messages"])
        retry_count = state["retry_count"]
        tool_result = state["tool_result"]
        error_type = state["error_type"]
        error_message = state["error_message"]
        has_success = state["has_tool_success"]
        has_failure = state["has_tool_failure"]
        degraded = state["degraded"]

        for raw_call in raw_calls:
            name = raw_call["function"]["name"]
            try:
                arguments = json.loads(raw_call["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                arguments = None

            if not isinstance(arguments, dict):
                messages.append(
                    _tool_message(
                        raw_call,
                        {
                            "error": "工具参数不是合法的 JSON 对象",
                            "error_type": "InvalidArgumentsError",
                        },
                    )
                )
                has_failure = True
                error_type = "InvalidArgumentsError"
                error_message = "工具参数不是合法的 JSON 对象"
                continue

            outcome = None
            attempt = 0
            while True:
                attempt += 1
                started = time.perf_counter()
                outcome = executor.execute(name, arguments)
                elapsed_ms = int((time.perf_counter() - started) * 1000)
                if recorder is not None:
                    recorder.record(
                        "tool_call",
                        node_name="execute_tools",
                        tool_name=name,
                        attempt=attempt,
                        latency_ms=elapsed_ms,
                        error_type=outcome.error_type,
                        payload={"ok": outcome.ok},
                    )
                if outcome.ok:
                    break
                if outcome.error_type not in RETRYABLE_ERROR_TYPES or attempt > max_retries:
                    break
                retry_count += 1
                delay = backoff_delay(attempt, base_delay, max_delay)
                if delay > 0:
                    time.sleep(delay)

            if outcome.ok:
                payload = outcome.result or {}
                tool_result = payload
                has_success = True
                error_type = None
                error_message = None
                messages.append(_tool_message(raw_call, payload))
            elif (
                allow_degrade
                and name in READ_ONLY_TOOLS
                and outcome.error_type in DEGRADABLE_ERROR_TYPES
            ):
                payload = {
                    "degraded": True,
                    "tool": name,
                    "reason": outcome.error_message,
                }
                tool_result = payload
                degraded = True
                error_type = None
                error_message = None
                messages.append(_tool_message(raw_call, payload))
            else:
                payload = {
                    "error": outcome.error_message,
                    "error_type": outcome.error_type,
                }
                error_type = outcome.error_type
                error_message = outcome.error_message
                has_failure = True
                messages.append(_tool_message(raw_call, payload))

        return {
            "messages": messages,
            "retry_count": retry_count,
            "tool_result": tool_result,
            "error_type": error_type,
            "error_message": error_message,
            "has_tool_success": has_success,
            "has_tool_failure": has_failure,
            "degraded": degraded,
        }

    return execute_tools
