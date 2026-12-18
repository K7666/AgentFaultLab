"""会话层测试：多轮记忆 + 流式事件。"""

from app.agent.conversation import open_checkpointer, run_turn, stream_turn
from app.agent.graph import build_resilient_graph
from app.agent.provider import MockProvider


def test_multi_turn_conversation_is_persisted(fresh_db):
    with open_checkpointer() as saver:
        graph = build_resilient_graph(provider=MockProvider(), checkpointer=saver)
        first = run_turn(graph, "t-1", "get_order order-001")
        second = run_turn(graph, "t-1", "calculate_refund_amount order-002")

    assert second["messages"][: len(first["messages"])] == first["messages"]
    assert any(
        "order-001" in (message.get("content") or "")
        for message in second["messages"][: len(first["messages"])]
    )
    assert second["status"] == "succeeded"


def test_stream_turn_emits_events(fresh_db):
    with open_checkpointer() as saver:
        graph = build_resilient_graph(provider=MockProvider(), checkpointer=saver)
        events = list(stream_turn(graph, "t-2", "get_order order-001"))

    names = [name for name, _ in events]
    assert names[0] == "start"
    assert "tool_calls" in names
    assert "tool_result" in names
    assert "answer" in names
    assert names[-1] == "done"
    assert events[-1][1]["status"] == "succeeded"
