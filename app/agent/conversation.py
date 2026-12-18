"""会话层：短期记忆（checkpointer + 滚动摘要）+ 长期记忆自动提取 + 流式事件。"""

import logging
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver

from app import db as db_module
from app.agent.provider import LLMProvider, MockProvider, get_provider
from app.agent.state import AgentState, new_state
from app.memory import add_memory

logger = logging.getLogger(__name__)

MAX_MESSAGES_BEFORE_SUMMARY = 16
RECENT_MESSAGES_TO_KEEP = 6


@contextmanager
def open_checkpointer():
    """打开保存对话状态的 SQLite checkpointer（checkpoint 表会自动创建）。"""
    conn = sqlite3.connect(str(db_module.DB_PATH), check_same_thread=False)
    try:
        yield SqliteSaver(conn)
    finally:
        conn.close()


def _conversation_key(user_id: str, thread_id: str) -> str:
    """会话在 checkpointer 里的 key：同一 thread_id 在不同用户之间完全隔离。"""
    return f"{user_id}:{thread_id}"


def _compact_history(
    previous: list[dict[str, Any]],
    provider: LLMProvider | MockProvider,
    max_messages: int = MAX_MESSAGES_BEFORE_SUMMARY,
    keep_recent: int = RECENT_MESSAGES_TO_KEEP,
) -> list[dict[str, Any]]:
    """对话太长时：把旧消息压成一条摘要，只保留最近几轮。

    摘要里保留用户目标、关键订单号、偏好等；完整的旧消息由 checkpointer 覆盖舍弃。
    """
    if len(previous) <= max_messages:
        return previous

    leading_system: list[dict[str, Any]] = []
    rest = previous
    if rest and rest[0].get("role") == "system":
        leading_system = [rest[0]]
        rest = rest[1:]

    split = max(0, len(rest) - keep_recent)
    while split < len(rest) and rest[split].get("role") != "user":
        split += 1
    if split <= 0 or split >= len(rest):
        return previous

    older, recent = rest[:split], rest[split:]
    try:
        summary = provider.summarize(older)
    except Exception:  # noqa: BLE001 - 摘要失败不能影响本轮对话
        logger.warning("对话摘要失败，本轮不压缩历史", exc_info=True)
        return previous
    if not summary.strip():
        return previous

    summary_message = {"role": "system", "content": f"更早对话的摘要：\n{summary}"}
    return leading_system + [summary_message] + recent


def _turn_input(
    graph,
    user_id: str,
    thread_id: str,
    user_request: str,
    provider: LLMProvider | MockProvider,
    run_id: str | None = None,
) -> tuple[AgentState, dict[str, Any]]:
    """给同一用户同一 thread 的历史消息后面追加本轮用户消息（必要时先压缩历史）。"""
    config = {"configurable": {"thread_id": _conversation_key(user_id, thread_id)}}
    snapshot = graph.get_state(config)
    previous = list((snapshot.values or {}).get("messages", []))
    previous = _compact_history(previous, provider)

    state = new_state(run_id or str(uuid.uuid4()), user_request, user_id=user_id)
    if previous:
        state["messages"] = previous + [{"role": "user", "content": user_request}]
    return state, config


def _remember_turn(
    provider: LLMProvider | MockProvider,
    user_id: str,
    thread_id: str,
    new_messages: list[dict[str, Any]],
) -> None:
    """回答结束后：让模型从本轮对话中提取长期事实，写入该用户的向量记忆库。"""
    source = [
        message
        for message in new_messages
        if message.get("role") in ("user", "assistant") and message.get("content")
    ]
    if not source:
        return
    try:
        facts = provider.extract_memories(source) or []
    except Exception:  # noqa: BLE001 - 记忆提取失败不能影响主回答
        logger.warning("自动记忆提取失败（不影响本轮回答）", exc_info=True)
        return

    for fact in facts:
        if isinstance(fact, dict):
            kind = str(fact.get("kind") or "fact")
            content = str(fact.get("content") or "").strip()
        else:
            kind = "fact"
            content = str(fact).strip()
        if not content:
            continue
        try:
            add_memory(content, user_id=user_id, kind=kind, thread_id=thread_id)
        except Exception:  # noqa: BLE001 - 记忆写入失败不能影响主回答
            logger.warning("写入长期记忆失败（不影响本轮回答）", exc_info=True)


def run_turn(
    graph,
    user_id: str,
    thread_id: str,
    user_request: str,
    run_id: str | None = None,
    provider=None,
) -> AgentState:
    """执行一轮对话（非流式）：自动记忆提取 + 长对话摘要。"""
    active_provider = provider or get_provider()
    state, config = _turn_input(graph, user_id, thread_id, user_request, active_provider, run_id)
    input_count = len(state["messages"])
    final = graph.invoke(state, config=config)
    # 从本轮用户消息开始取：本轮 user 消息 + 随后的 assistant/tool 消息
    _remember_turn(
        active_provider,
        user_id,
        thread_id,
        final.get("messages", [])[max(0, input_count - 1) :],
    )
    return final


def _message_events(message: dict[str, Any]) -> Iterator[tuple[str, dict[str, Any]]]:
    """把一条新消息转成对前端有意义的 SSE 事件。"""
    role = message.get("role")
    if role == "assistant":
        calls = message.get("tool_calls") or []
        if calls:
            yield (
                "tool_calls",
                {
                    "calls": [
                        {
                            "id": call.get("id"),
                            "name": call.get("function", {}).get("name"),
                            "arguments": call.get("function", {}).get("arguments"),
                        }
                        for call in calls
                    ]
                },
            )
        if message.get("content"):
            yield "answer", {"content": message["content"]}
    elif role == "tool":
        yield (
            "tool_result",
            {
                "name": message.get("name"),
                "tool_call_id": message.get("tool_call_id"),
                "content": message.get("content"),
            },
        )


def stream_turn(
    graph,
    user_id: str,
    thread_id: str,
    user_request: str,
    provider=None,
) -> Iterator[tuple[str, dict[str, Any]]]:
    """执行一轮对话，并把过程中的关键节点实时 yield 出来。

    产出 (事件名, 数据)：
    - start：本轮 run_id / user_id / thread_id
    - tool_calls：模型决定调用工具
    - tool_result：工具执行结果
    - answer：模型写的回答
    - done：本轮最终状态
    """
    active_provider = provider or get_provider()
    state, config = _turn_input(graph, user_id, thread_id, user_request, active_provider)
    input_count = len(state["messages"])
    yield (
        "start",
        {
            "user_id": user_id,
            "thread_id": thread_id,
            "run_id": state["run_id"],
        },
    )

    message_count = input_count
    for chunk in graph.stream(state, config=config, stream_mode="updates"):
        for _node, update in chunk.items():
            if not isinstance(update, dict):
                continue
            messages = update.get("messages") or []
            if messages:
                new_messages = messages[message_count:]
                message_count = len(messages)
            else:
                new_messages = []
            for message in new_messages:
                yield from _message_events(message)

            if update.get("final_answer") and not any(
                message.get("role") == "assistant" for message in new_messages
            ):
                yield (
                    "answer",
                    {
                        "content": update["final_answer"],
                        "status": update.get("status"),
                        "error_type": update.get("error_type"),
                    },
                )

    final = graph.get_state(config).values or {}
    _remember_turn(
        active_provider,
        user_id,
        thread_id,
        list(final.get("messages", []))[max(0, input_count - 1) :],
    )
    yield (
        "done",
        {
            "user_id": user_id,
            "thread_id": thread_id,
            "status": final.get("status"),
            "final_answer": final.get("final_answer"),
        },
    )
