"""会话层测试：多轮记忆、自动提取、多用户隔离、滚动摘要、流式事件。"""

from app.agent.conversation import (
    _compact_history,
    open_checkpointer,
    run_turn,
    stream_turn,
)
from app.agent.graph import build_resilient_graph
from app.agent.provider import MockProvider, ModelReply
from app.memory import list_memories


class MemoryProvider(MockProvider):
    """模拟一个能从本轮对话里提取长期事实的模型。"""

    def decide(self, messages, tools):
        return ModelReply(content="好的，我明白了。")

    def extract_memories(self, messages):
        user_texts = [
            str(message.get("content") or "")
            for message in messages
            if message.get("role") == "user"
        ]
        if any("我喜欢用中文回答" in text for text in user_texts):
            return [{"kind": "preference", "content": "用户喜欢用中文回答"}]
        return []


def test_multi_turn_conversation_is_persisted(fresh_db):
    provider = MockProvider()
    with open_checkpointer() as saver:
        graph = build_resilient_graph(provider=provider, checkpointer=saver)
        first = run_turn(graph, "u1", "t-1", "get_order order-001", provider=provider)
        second = run_turn(
            graph,
            "u1",
            "t-1",
            "calculate_refund_amount order-002",
            provider=provider,
        )

    assert second["messages"][: len(first["messages"])] == first["messages"]
    assert any(
        "order-001" in (message.get("content") or "")
        for message in second["messages"][: len(first["messages"])]
    )
    assert second["status"] == "succeeded"


def test_facts_are_extracted_automatically(fresh_db):
    provider = MemoryProvider()
    with open_checkpointer() as saver:
        graph = build_resilient_graph(provider=provider, checkpointer=saver)
        run_turn(graph, "u1", "t-mem", "我喜欢用中文回答", provider=provider)

    memories = list_memories(user_id="u1")
    assert {"kind": "preference", "content": "用户喜欢用中文回答"} in memories
    assert list_memories(user_id="u2") == []


def test_conversations_are_isolated_by_user(fresh_db):
    provider = MockProvider()
    with open_checkpointer() as saver:
        graph = build_resilient_graph(provider=provider, checkpointer=saver)
        u1 = run_turn(graph, "u1", "same-thread", "get_order order-001", provider=provider)
        u2 = run_turn(graph, "u2", "same-thread", "get_order order-002", provider=provider)

    assert len(u1["messages"]) == len(u2["messages"])
    assert all("order-001" not in (message.get("content") or "") for message in u2["messages"])


def test_long_history_is_compacted_into_summary(fresh_db):
    provider = MockProvider()
    previous = [{"role": "system", "content": "系统提示"}]
    for index in range(10):
        previous.append({"role": "user", "content": f"问题{index}"})
        previous.append({"role": "assistant", "content": f"回答{index}"})

    compacted = _compact_history(previous, provider, max_messages=5, keep_recent=2)

    assert len(compacted) < len(previous)
    assert any(
        message.get("role") == "system" and "更早对话的摘要" in (message.get("content") or "")
        for message in compacted
    )
    assert compacted[-1]["content"] == "回答9"


def test_stream_turn_emits_events(fresh_db):
    provider = MockProvider()
    with open_checkpointer() as saver:
        graph = build_resilient_graph(provider=provider, checkpointer=saver)
        events = list(stream_turn(graph, "u1", "t-2", "get_order order-001", provider=provider))

    names = [name for name, _ in events]
    assert names[0] == "start"
    assert "tool_calls" in names
    assert "tool_result" in names
    assert "answer" in names
    assert names[-1] == "done"
    assert events[-1][1]["status"] == "succeeded"
