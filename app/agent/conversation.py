"""会话层：多轮对话记忆（LangGraph checkpointer）+ 流式事件输出。"""

import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver

from app import db as db_module
from app.agent.state import AgentState, new_state


@contextmanager
def open_checkpointer():
    """打开保存对话状态的 SQLite checkpointer（checkpoint 表会自动创建）。"""
    conn = sqlite3.connect(str(db_module.DB_PATH), check_same_thread=False)
    try:
        yield SqliteSaver(conn)
    finally:
        conn.close()


def _turn_input(
    graph,
    thread_id: str,
    user_request: str,
    run_id: str | None = None,
) -> tuple[AgentState, dict[str, Any]]:
    """给同一 thread 的历史消息后面追加本轮用户消息。"""
    config = {"configurable": {"thread_id": thread_id}}
    snapshot = graph.get_state(config)
    previous = list((snapshot.values or {}).get("messages", []))

    state = new_state(run_id or str(uuid.uuid4()), user_request)
    if previous:
        state["messages"] = previous + [{"role": "user", "content": user_request}]
    return state, config


def run_turn(graph, thread_id: str, user_request: str, run_id: str | None = None) -> AgentState:
    """执行一轮对话（非流式）。"""
    state, config = _turn_input(graph, thread_id, user_request, run_id)
    return graph.invoke(state, config=config)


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


def stream_turn(graph, thread_id: str, user_request: str) -> Iterator[tuple[str, dict[str, Any]]]:
    """执行一轮对话，并把过程中的关键节点实时 yield 出来。

    产出 (事件名, 数据)：
    - start：本轮 run_id
    - tool_calls：模型决定调用工具
    - tool_result：工具执行结果
    - answer：模型写的回答
    - done：本轮最终状态
    """
    state, config = _turn_input(graph, thread_id, user_request)
    yield "start", {"thread_id": thread_id, "run_id": state["run_id"]}

    message_count = len(state["messages"])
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
    yield (
        "done",
        {
            "thread_id": thread_id,
            "status": final.get("status"),
            "final_answer": final.get("final_answer"),
        },
    )
