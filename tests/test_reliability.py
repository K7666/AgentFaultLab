"""可靠性组件测试：故障注入、退避、熔断。"""

import pytest

from app.agent.nodes import backoff_delay
from app.errors import CircuitOpenError, RetryableToolError, UnknownOutcomeError
from app.reliability.circuit_breaker import CircuitBreaker
from app.reliability.executor import ResilientToolExecutor
from app.reliability.faults import FaultInjector, FaultSpec


class FakeClock:
    """假时钟：让「等 5 秒」变成「把数字加 5」。"""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_timeout_fires_exactly_on_configured_call():
    inj = FaultInjector(
        FaultSpec(tool="create_refund", type="timeout", trigger_on_call=2)
    )
    inj.before_call("create_refund")          # 第 1 次：放行
    with pytest.raises(RetryableToolError):
        inj.before_call("create_refund")      # 第 2 次：触发
    inj.before_call("create_refund")          # 第 3 次：已恢复


def test_fault_ignores_other_tools():
    inj = FaultInjector(FaultSpec(tool="create_ticket", type="timeout"))
    inj.before_call("get_order")              # 不该抛


def test_response_lost_raises_after_call():
    inj = FaultInjector(
        FaultSpec(tool="create_refund", type="response_lost_after_side_effect")
    )
    inj.before_call("create_refund")          # 放行，副作用会发生
    with pytest.raises(UnknownOutcomeError):
        inj.after_call("create_refund", {"refund_no": "RF-1"})


def test_backoff_delay_doubles_and_caps():
    assert backoff_delay(1, 0.1, 2.0) == pytest.approx(0.1)
    assert backoff_delay(2, 0.1, 2.0) == pytest.approx(0.2)
    assert backoff_delay(3, 0.1, 2.0) == pytest.approx(0.4)
    assert backoff_delay(5, 0.1, 2.0) == pytest.approx(1.6)
    assert backoff_delay(10, 0.1, 2.0) == pytest.approx(2.0)


def test_breaker_opens_at_threshold_and_rejects():
    clock = FakeClock()
    breaker = CircuitBreaker(failure_threshold=2, cooldown_seconds=5, clock=clock)

    breaker.before_call("t")
    breaker.record_failure()
    breaker.before_call("t")
    breaker.record_failure()

    assert breaker.state == "open"
    with pytest.raises(CircuitOpenError):
        breaker.before_call("t")


def test_breaker_half_open_failure_reopens():
    clock = FakeClock()
    breaker = CircuitBreaker(failure_threshold=1, cooldown_seconds=5, clock=clock)

    breaker.before_call("t")
    breaker.record_failure()
    assert breaker.state == "open"

    clock.now += 6
    breaker.before_call("t")
    assert breaker.state == "half_open"

    breaker.record_failure()
    assert breaker.state == "open"


def test_breaker_half_open_success_closes():
    clock = FakeClock()
    breaker = CircuitBreaker(failure_threshold=1, cooldown_seconds=5, clock=clock)

    breaker.before_call("t")
    breaker.record_failure()

    clock.now += 6
    breaker.before_call("t")
    breaker.record_success()
    assert breaker.state == "closed"
    assert breaker.failures == 0


def test_breaker_is_isolated_per_tool(fresh_db):
    executor = ResilientToolExecutor(
        FaultInjector(FaultSpec(tool="create_ticket", type="timeout", times=10)),
        breaker_factory=lambda: CircuitBreaker(failure_threshold=1),
    )

    bad = executor.execute(
        "create_ticket",
        {"order_no": "order-001", "reason": "x", "idempotency_key": "iso-1"},
    )
    assert bad.ok is False
    assert executor.breaker_state("create_ticket") == "open"

    good = executor.execute("get_order", {"order_no": "order-001"})
    assert good.ok is True
    assert executor.breaker_state("get_order") == "closed"