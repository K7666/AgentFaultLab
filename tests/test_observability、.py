"""事件记录、存储与回放测试。"""

import pytest

from app.observability.event_store import EventStore
from app.observability.events import Event, EventRecorder
from app.observability.replay import replay_run


def test_recorder_creates_events_with_run_id():
    recorder = EventRecorder("run-1")
    event = recorder.record("run_start", payload={"scenario": "base_get_order"})
    assert event.run_id == "run-1"
    assert event.event_type == "run_start"
    assert event.payload == {"scenario": "base_get_order"}
    assert recorder.events == [event]


def test_append_and_list_round_trip(fresh_db):
    recorder = EventRecorder("run-1")
    recorder.record("run_start")
    recorder.record(
        "tool_call",
        tool_name="get_order",
        attempt=1,
        latency_ms=5,
        error_type="RetryableToolError",
        payload={"ok": False},
    )
    recorder.record("run_end", payload={"status": "failed", "retry_count": 0})

    store = EventStore()
    assert store.append_many(recorder.events) == 3

    events = store.list_by_run("run-1")
    assert [e.event_type for e in events] == ["run_start", "tool_call", "run_end"]
    assert events[1].tool_name == "get_order"
    assert events[1].payload == {"ok": False}
    assert events[2].payload == {"status": "failed", "retry_count": 0}


def test_append_many_with_empty_list_returns_zero(fresh_db):
    assert EventStore().append_many([]) == 0


def test_same_timestamp_keeps_insertion_order(fresh_db):
    store = EventStore()
    ts = "2026-12-13T00:00:00.000+00:00"
    events = [
        Event(
            event_id=f"e{i}",
            run_id="run-2",
            timestamp=ts,
            event_type="node",
            node_name=f"node{i}",
        )
        for i in range(3)
    ]
    store.append_many(events)
    got = store.list_by_run("run-2")
    assert [e.node_name for e in got] == ["node0", "node1", "node2"]


def test_replay_rebuilds_result(fresh_db):
    recorder = EventRecorder("run-3")
    recorder.record("run_start")
    recorder.record("node", node_name="understand_request", latency_ms=1)
    recorder.record(
        "tool_call",
        tool_name="create_refund",
        attempt=1,
        latency_ms=2,
        error_type="UnknownOutcomeError",
        payload={"ok": False},
    )
    recorder.record("node", node_name="handle_failure", latency_ms=100)
    recorder.record("node", node_name="build_answer", latency_ms=1)
    recorder.record(
        "run_end",
        payload={"status": "succeeded", "retry_count": 1, "duration_ms": 105},
    )
    store = EventStore()
    store.append_many(recorder.events)

    result = replay_run(store, "run-3")
    assert result.status == "succeeded"
    assert result.retry_count == 1
    assert result.duration_ms == 105
    assert result.node_sequence == ["understand_request", "handle_failure", "build_answer"]
    assert result.tool_calls[0] == {
        "tool": "create_refund",
        "attempt": 1,
        "ok": False,
        "error_type": "UnknownOutcomeError",
        "latency_ms": 2,
    }
    assert result.event_count == 6


def test_replay_missing_run_raises(fresh_db):
    with pytest.raises(ValueError):
        replay_run(EventStore(), "no-such-run")


def test_replay_is_read_only(fresh_db):
    from app.db import get_connection
    from app.tools import create_refund

    create_refund("order-001", 100, "ro-key")
    recorder = EventRecorder("run-ro")
    recorder.record(
        "run_end",
        payload={"status": "succeeded", "retry_count": 0, "duration_ms": 1},
    )
    store = EventStore()
    store.append_many(recorder.events)

    def counts():
        conn = get_connection()
        try:
            return (
                conn.execute("SELECT COUNT(*) FROM refunds").fetchone()[0],
                conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0],
            )
        finally:
            conn.close()

    before = counts()
    replay_run(store, "run-ro")
    assert counts() == before
