"""六项指标计算测试。"""

from app.evaluation.metrics import (
    TaskResult,
    average_tool_calls,
    duplicate_side_effect_rate,
    fault_recovery_rate,
    percentile,
    summarize,
    task_success_rate,
    tool_call_success_rate,
)


def make_result(**overrides):
    base = dict(
        scenario_id="s",
        version="resilient",
        status="succeeded",
        expected_status="succeeded",
        expected_refund_count=None,
        refund_delta=0,
        retry_count=0,
        duration_ms=10,
        tool_calls_total=1,
        tool_calls_ok=1,
        has_write=False,
        fault_injected=False,
    )
    base.update(overrides)
    return TaskResult(**base)


def test_status_mismatch_is_not_success():
    assert make_result(status="failed").reached_expected is False


def test_success_requires_expected_refund_count():
    assert make_result(expected_refund_count=1, refund_delta=1).reached_expected is True

    dup = make_result(expected_refund_count=1, refund_delta=2)
    assert dup.reached_expected is False
    assert dup.duplicated is True

    missing = make_result(expected_refund_count=1, refund_delta=0)
    assert missing.reached_expected is False
    assert missing.duplicated is False


def test_success_requires_expected_ticket_count():
    assert make_result(expected_ticket_count=1, ticket_delta=1).reached_expected is True
    dup = make_result(expected_ticket_count=1, ticket_delta=2)
    assert dup.duplicated is True
    assert dup.reached_expected is False


def test_task_success_rate():
    results = [make_result(), make_result(status="failed")]
    assert task_success_rate(results) == 0.5
    assert task_success_rate([]) == 0.0


def test_fault_recovery_excludes_expected_failures():
    results = [
        make_result(fault_injected=True),
        make_result(fault_injected=True, status="failed"),
        make_result(fault_injected=True, status="failed", expected_status="failed"),
        make_result(fault_injected=False),
    ]
    assert fault_recovery_rate(results) == 0.5


def test_tool_call_success_rate():
    results = [
        make_result(tool_calls_total=2, tool_calls_ok=1),
        make_result(tool_calls_total=3, tool_calls_ok=3),
    ]
    assert tool_call_success_rate(results) == 0.8
    assert tool_call_success_rate([make_result(tool_calls_total=0, tool_calls_ok=0)]) == 0.0


def test_duplicate_rate_only_counts_write_tasks():
    results = [
        make_result(has_write=True, expected_refund_count=1, refund_delta=2),
        make_result(has_write=True, expected_refund_count=1, refund_delta=1),
        make_result(has_write=False),
    ]
    assert duplicate_side_effect_rate(results) == 0.5
    assert duplicate_side_effect_rate([make_result(has_write=False)]) == 0.0


def test_percentile_uses_nearest_rank():
    values = [
        10,
        12,
        15,
        18,
        20,
        22,
        25,
        28,
        30,
        33,
        35,
        38,
        40,
        45,
        50,
        55,
        60,
        70,
        90,
        120,
    ]
    assert percentile(values, 0.95) == 90
    assert percentile(values, 0.5) == 33
    assert percentile([], 0.95) == 0


def test_average_tool_calls():
    results = [make_result(tool_calls_total=2), make_result(tool_calls_total=4)]
    assert average_tool_calls(results) == 3.0
    assert average_tool_calls([]) == 0.0


def test_summarize_has_ascii_keys_and_counts():
    results = [
        make_result(
            fault_injected=True,
            duration_ms=20,
            retry_count=1,
            tool_calls_total=2,
            tool_calls_ok=1,
        )
    ]
    snap = summarize(results)
    assert set(snap) == {
        "task_count",
        "success_count",
        "task_success_rate",
        "fault_recovery_rate",
        "tool_call_success_rate",
        "duplicate_side_effect_rate",
        "p95_latency_ms",
        "avg_tool_calls",
        "avg_retries",
    }
    assert snap["task_count"] == 1
    assert snap["success_count"] == 1
    assert snap["avg_retries"] == 1.0
    assert snap["p95_latency_ms"] == 20
