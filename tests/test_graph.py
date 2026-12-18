"""图级测试：模型决策 → 工具执行 → 模型回答 的 Agent 循环。"""

import uuid

import pytest

from app.agent.graph import build_baseline_graph, build_resilient_graph
from app.agent.provider import ModelReply, ToolCall
from app.agent.state import new_state
from app.memory import list_memories, save_memory
from app.reliability.faults import FaultInjector, FaultSpec


class ScriptedProvider:
    """按剧本依次返回模型决策，并记录每次看到的对话。"""

    def __init__(self, replies):
        self.replies = list(replies)
        self.seen_messages = []

    def decide(self, messages, tools):
        self.seen_messages.append([dict(message) for message in messages])
        return self.replies.pop(0)


@pytest.fixture
def baseline(fresh_db):
    return build_baseline_graph()


@pytest.fixture
def resilient(fresh_db):
    return build_resilient_graph()


def _run(graph, request):
    return graph.invoke(new_state(str(uuid.uuid4()), request))


def test_query_order_succeeds(baseline):
    out = _run(baseline, "get_order order-001")
    assert out["status"] == "succeeded"
    assert out["tool_result"]["total_cents"] == 4990
    assert "order-001" in out["final_answer"]
    assert out["retry_count"] == 0


def test_missing_order_fails(baseline):
    out = _run(baseline, "get_order order-999")
    assert out["status"] == "failed"
    assert out["error_type"] == "NonRetryableToolError"
    assert out["retry_count"] == 0
    assert "订单不存在" in out["final_answer"]


def test_unparsable_request_fails_early(baseline):
    out = _run(baseline, "随便乱写")
    assert out["status"] == "failed"
    assert out["error_type"] == "NonRetryableToolError"
    assert out["tool_result"] is None


def test_model_sees_tool_result_and_answers(fresh_db):
    provider = ScriptedProvider(
        [
            ModelReply(tool_calls=[ToolCall("get_order", {"order_no": "order-001"}, "call-1")]),
            ModelReply(content="订单 order-001 已查到。"),
        ]
    )
    graph = build_baseline_graph(provider=provider)
    out = _run(graph, "看看 order-001")

    assert out["status"] == "succeeded"
    assert out["final_answer"] == "订单 order-001 已查到。"
    assert len(provider.seen_messages) == 2
    second = provider.seen_messages[1]
    assert any(message.get("role") == "tool" for message in second)
    assert any(
        "order-001" in (message.get("content") or "")
        for message in second
        if message.get("role") == "tool"
    )


def test_agent_can_call_multiple_tools(fresh_db):
    provider = ScriptedProvider(
        [
            ModelReply(tool_calls=[ToolCall("get_order", {"order_no": "order-001"}, "c1")]),
            ModelReply(
                tool_calls=[ToolCall("calculate_refund_amount", {"order_no": "order-001"}, "c2")]
            ),
            ModelReply(content="订单 order-001 最多可退 4990 分。"),
        ]
    )
    graph = build_baseline_graph(provider=provider)
    out = _run(graph, "查一下能退多少")

    assert out["status"] == "succeeded"
    assert out["final_answer"] == "订单 order-001 最多可退 4990 分。"
    assert out["step_count"] == 2
    assert len(provider.seen_messages) == 3


def test_unknown_tool_is_reported_to_model(fresh_db):
    provider = ScriptedProvider(
        [
            ModelReply(tool_calls=[ToolCall("drop_database", {}, "c1")]),
            ModelReply(content="这个工具不存在。"),
        ]
    )
    graph = build_baseline_graph(provider=provider)
    out = _run(graph, "随便")

    assert out["status"] == "failed"
    assert out["error_type"] == "UnknownToolError"
    assert out["final_answer"] == "这个工具不存在。"


def test_refund_through_graph_writes_once(fresh_db, resilient):
    out = _run(resilient, "create_refund order-001 100 graph-key-1")
    assert out["status"] == "succeeded"
    assert out["tool_result"]["amount_cents"] == 100

    from app import db as db_module

    conn = db_module.get_connection()
    try:
        count = conn.execute("SELECT COUNT(*) AS c FROM refunds").fetchone()["c"]
    finally:
        conn.close()
    assert count == 1


def test_read_only_failure_degrades(fresh_db):
    graph = build_resilient_graph(
        injector=FaultInjector(FaultSpec(tool="get_order", type="timeout", times=10)),
        max_retries=1,
        base_delay=0,
    )
    out = _run(graph, "get_order order-001")
    assert out["status"] == "degraded"
    assert out["tool_result"]["degraded"] is True
    assert out["error_type"] is None


def test_write_failure_does_not_degrade(fresh_db):
    graph = build_resilient_graph(
        injector=FaultInjector(FaultSpec(tool="create_refund", type="timeout", times=10)),
        max_retries=1,
        base_delay=0,
    )
    out = _run(graph, "create_refund order-001 100 nodegrade-key-1")
    assert out["status"] == "failed"
    assert out["tool_result"] is None


def test_model_can_save_long_term_memory(fresh_db):
    provider = ScriptedProvider(
        [
            ModelReply(
                tool_calls=[ToolCall("save_memory", {"content": "用户偏好 order-002"}, "c1")]
            ),
            ModelReply(content="已记住。"),
        ]
    )
    graph = build_baseline_graph(provider=provider)
    out = _run(graph, "请记住我偏好 order-002")
    assert out["status"] == "succeeded"
    assert "用户偏好 order-002" in list_memories()


def test_long_term_memory_is_injected_into_prompt(fresh_db):
    save_memory("用户是 VIP 客户")
    provider = ScriptedProvider([ModelReply(content="知道了")])
    graph = build_baseline_graph(provider=provider)
    _run(graph, "你好")
    first_call = provider.seen_messages[0]
    system_messages = [message for message in first_call if message.get("role") == "system"]
    assert any("VIP 客户" in (message.get("content") or "") for message in system_messages)
