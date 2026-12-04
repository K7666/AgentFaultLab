"""图级集成测试：走完整张图，验证状态流转和最终状态。"""

import uuid

import pytest

from app.agent import nodes
from app.agent.graph import build_baseline_graph, build_resilient_graph
from app.agent.state import new_state
from app.reliability.faults import FaultInjector, FaultSpec


@pytest.fixture
def baseline():
    return build_baseline_graph()


@pytest.fixture
def resilient():
    return build_resilient_graph()


def _run(graph, request):
    return graph.invoke(new_state(str(uuid.uuid4()), request))


def test_query_order_succeeds(baseline):
    out = _run(baseline, "get_order order-001")
    assert out["status"] == "succeeded"
    assert out["tool_result"]["total_cents"] == 4990
    assert "order-001" in out["final_answer"]
    assert out["retry_count"] == 0


def test_missing_order_enters_handle_failure(baseline):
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


def test_prepare_tool_call_rejects_unknown_tool():
    state = new_state("run-x", "get_order order-001")
    state["tool_name"] = "drop_database"
    patch = nodes.prepare_tool_call(state)
    assert patch["error_type"] == "UnknownToolError"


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
        injector=FaultInjector(
            FaultSpec(tool="get_order", type="timeout", times=10)
        ),
        max_retries=1,
        base_delay=0,
    )
    out = _run(graph, "get_order order-001")
    assert out["status"] == "degraded"
    assert out["tool_result"]["degraded"] is True
    assert out["error_type"] is None


def test_write_failure_does_not_degrade(fresh_db):
    graph = build_resilient_graph(
        injector=FaultInjector(
            FaultSpec(tool="create_refund", type="timeout", times=10)
        ),
        max_retries=1,
        base_delay=0,
    )
    out = _run(graph, "create_refund order-001 100 nodegrade-key-1")
    assert out["status"] == "failed"
    assert out["tool_result"] is None