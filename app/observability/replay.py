"""轨迹回放：把一条历史轨迹重演出来，不执行任何真实操作。

关键约束：本模块只读 events 表，绝不调用工具、绝不写业务表。
"""

from dataclasses import dataclass, field   #dataclass：定义 ReplayResult。field：给 dataclass 字段设置默认值工厂。
from typing import Any  #Any：dict[str, Any] 里的任意类型。

from app.observability.event_store import EventStore   #事件存储，提供 list_by_run 读事件。


@dataclass
class ReplayResult:
    """一次回放的结果：把散落的事件重组成可读的形状。"""

    run_id: str
    status: str       #最终状态
    retry_count: int
    duration_ms: int | None    #总耗时毫秒，可能没有
    node_sequence: list[str] = field(default_factory=list)    #经过的节点顺序   (default_factory=list 表示“每次创建实例时，调用一次 list() 创建一个新列表”。)
    tool_calls: list[dict[str, Any]] = field(default_factory=list)   #每次工具调用的摘要
    event_count: int = 0       #一共读了多少条事件


def replay_run(store: EventStore, run_id: str) -> ReplayResult:
    """按 run_id 取事件，重组为回放结果。只读，无副作用。"""
    events = store.list_by_run(run_id)   #按 run_id 查出所有事件，按 timestamp, rowid 排序。返回 list[Event]。
    if not events:
        raise ValueError(f"没有找到 run_id={run_id} 的事件")
    # 这些是“重组过程中”的临时变量，最后用来构造 ReplayResult。
    status = "unknown"                 #如果没找到 run_end 事件，状态未知。
    retry_count = 0
    duration_ms: int | None = None
    nodes: list[str] = []              #空列表，收集节点名。
    calls: list[dict[str, Any]] = []   #空列表，收集工具调用摘要。



    for event in events:
        payload = event.payload or {}    #先取出 payload，如果 payload 是 None，用空字典 {}

        if event.event_type == "run_end":       #run_end 事件
            status = payload.get("status", "unknown")
            retry_count = payload.get("retry_count", 0)
            duration_ms = payload.get("duration_ms")

        elif event.event_type == "node" and event.node_name:   #node 事件
            nodes.append(event.node_name)

        elif event.event_type == "tool_call":         #tool_call 事件
            calls.append(
                {
                    "tool": event.tool_name,
                    "attempt": event.attempt,
                    "ok": payload.get("ok"),
                    "error_type": event.error_type,
                    "latency_ms": event.latency_ms,
                }
            )

    return ReplayResult(
        run_id=run_id,
        status=status,
        retry_count=retry_count,
        duration_ms=duration_ms,
        node_sequence=nodes,
        tool_calls=calls,
        event_count=len(events),
    )