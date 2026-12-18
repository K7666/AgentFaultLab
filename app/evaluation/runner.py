"""运行器：把场景真的跑一遍，产出可算指标的原始结果。"""

import time
import uuid
from pathlib import Path

from app.agent.graph import build_baseline_graph, build_naive_graph, build_resilient_graph
from app.agent.provider import MockProvider
from app.agent.state import new_state
from app.db import get_connection, init_db
from app.evaluation.metrics import TaskResult
from app.evaluation.scenario import Scenario, load_scenarios
from app.observability.event_store import EventStore
from app.observability.events import EventRecorder
from app.reliability.executor import (
    WRITE_TOOLS,  # 写工具白名单。只有这两个工具会产生业务副作用。用来判断“这次任务有没有写操作”
)
from app.reliability.faults import FaultInjector

VERSIONS = (
    "baseline",
    "naive",
    "resilient",
)  # 要跑的两个版本。run_all 默认对每个场景跑这两个版本。


def reset_business_data() -> None:
    """清空业务表并重新灌种子数据。

    只清 orders/tickets/refunds，不动 events —— 事件要留作报告证据。
    删除顺序必须先子表后父表，否则外键会挡住。
    """
    conn = get_connection()
    try:
        conn.execute("DELETE FROM refunds")
        conn.execute("DELETE FROM tickets")
        conn.execute("DELETE FROM orders")
        conn.commit()
    finally:
        conn.close()
    init_db()  # 清空后重新灌三条种子订单


def _count(sql: str) -> int:  # 执行一条 SELECT COUNT(*)，返回整数。
    conn = get_connection()
    try:
        return int(
            conn.execute(sql).fetchone()[0]
        )  # .fetchone()[0]：取第一行第一列，就是计数结果。
    finally:
        conn.close()


def write_counts() -> tuple[int, int]:  # 返回一个二元组：(refunds 行数, tickets 行数)。
    """返回 (退款行数, 工单行数)。副作用只认数据库，不认 Agent 的话。"""
    return (
        _count("SELECT COUNT(*) FROM refunds"),
        _count("SELECT COUNT(*) FROM tickets"),
    )


def run_one(
    scenario: Scenario,
    version: str,
    store: EventStore,
    max_retries: int = 3,
    base_delay: float = 0.1,
) -> TaskResult:
    """跑一个场景的一个版本，返回一条可聚合的结果。"""
    reset_business_data()  # 每个场景每个版本开始前，业务表回到干净状态。

    run_id = str(uuid.uuid4())  # 每次运行一个唯一 UUID。
    recorder = EventRecorder(run_id)  # 事件记录器，绑定这个 run_id。
    recorder.record(
        "run_start",  # 记录一条 run_start 事件
        payload={
            "scenario": scenario.id,  # 场景 id
            "version": version,  # 版本
            "request": scenario.request,  # 请求
        },
    )

    injector = FaultInjector(
        scenario.fault
    )  # scenario.fault 是 YAML 里读出来的 FaultSpec | None。有故障配置：创建带规则的注入器。没故障配置（None）：创建空注入器，不注入故障。
    provider = MockProvider()  # 评测必须确定性：永远用 mock，不受 .env 影响
    if version == "baseline":
        graph = build_baseline_graph(injector=injector, recorder=recorder, provider=provider)
    elif version == "naive":
        graph = build_naive_graph(
            injector=injector,
            max_retries=max_retries,
            base_delay=base_delay,
            recorder=recorder,
            provider=provider,
        )
    else:
        graph = build_resilient_graph(
            injector=injector,
            max_retries=max_retries,
            base_delay=base_delay,
            recorder=recorder,
            provider=provider,
        )

    refunds_before, tickets_before = (
        write_counts()
    )  # 在跑图之前，数一下 refunds 和 tickets 有多少行。
    # 跑图并计时
    started = time.perf_counter()
    state = graph.invoke(new_state(run_id, scenario.request))
    duration_ms = int((time.perf_counter() - started) * 1000)
    # 计算增量
    refunds_after, tickets_after = write_counts()
    refund_delta = refunds_after - refunds_before
    ticket_delta = tickets_after - tickets_before
    # 记录 run_end 并落库
    recorder.record(
        "run_end",
        payload={
            "status": state["status"],
            "retry_count": state["retry_count"],
            "duration_ms": duration_ms,
            "refund_delta": refund_delta,
            "ticket_delta": ticket_delta,
        },
    )
    store.append_many(
        recorder.events
    )  # 先 record("run_end")，再 append_many。所以 run_end 也会被写进去。
    # 构造 TaskResult
    tool_events = [
        e for e in recorder.events if e.event_type == "tool_call"
    ]  # 从内存事件列表里筛出所有 tool_call 事件。
    tool_name = scenario.request.split()[0]

    return TaskResult(
        scenario_id=scenario.id,
        version=version,
        status=state["status"],
        expected_status=scenario.expected.status,
        expected_refund_count=scenario.expected.refund_count,
        refund_delta=refund_delta,
        ticket_delta=ticket_delta,
        expected_ticket_count=scenario.expected.ticket_count,
        retry_count=state["retry_count"],
        duration_ms=duration_ms,
        tool_calls_total=len(tool_events),
        tool_calls_ok=sum(1 for e in tool_events if (e.payload or {}).get("ok")),
        has_write=tool_name in WRITE_TOOLS,
        fault_injected=scenario.fault is not None,
        run_id=run_id,
    )


# 循环跑所有场景
def run_all(
    scenarios: list[Scenario],
    versions: tuple[str, ...] = VERSIONS,
    max_retries: int = 3,
    base_delay: float = 0.1,
) -> list[TaskResult]:
    """把每个场景跑一遍每个版本。"""
    store = EventStore()
    results: list[TaskResult] = []
    for scenario in scenarios:
        for version in versions:
            results.append(
                run_one(
                    scenario,
                    version,
                    store,
                    max_retries=max_retries,
                    base_delay=base_delay,
                )
            )
    return results


# 加载两个目录（读 scenarios/baseline/ 下所有 YAML；读 scenarios/faults/ 下所有 YAML；两个列表拼接。）
def load_all_scenarios(root: Path = Path("scenarios")) -> list[Scenario]:
    return (
        load_scenarios(root / "baseline")
        + load_scenarios(root / "business")
        + load_scenarios(root / "faults")
    )
