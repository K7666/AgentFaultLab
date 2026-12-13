"""事件模型与记录器：Agent 运行的每一步都留下痕迹。"""

import uuid
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, ConfigDict


def now_iso() -> str:  #生成当前时间字符串
    """当前时间的 ISO 文本（精确到毫秒），统一用 UTC。"""
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Event(BaseModel):  #一条事件的数据模型（这是 Pydantic 模型，对应数据库 events 表的列。）
    """一条结构化事件。"""

    model_config = ConfigDict(frozen=True)    #事件一旦创建，不可修改

    event_id: str
    run_id: str
    timestamp: str
    event_type: str
    node_name: str | None = None
    tool_name: str | None = None
    attempt: int | None = None
    latency_ms: int | None = None        #耗时，单位毫秒。
    error_type: str | None = None
    payload: dict[str, Any] | None = None  #附加数据
    agent_version: str = "0.1.0"           #Agent 版本号


class EventRecorder:      #收集事件的记录器
    """收集一次运行的事件，先放在内存里，跑完一次性落库。"""

    def __init__(self, run_id: str, agent_version: str = "0.1.0") -> None:
        self.run_id = run_id
        self.agent_version = agent_version
        self.events: list[Event] = []     #事件列表，先放内存（类型注解说明列表里装的是 Event 对象）。

    def record(           #记录一条事件
        self,
        event_type: str,
        *,                #* 是关键字参数分隔符。它后面的参数必须用关键字传，不能用位置传。
        node_name: str | None = None,
        tool_name: str | None = None,
        attempt: int | None = None,
        latency_ms: int | None = None,
        error_type: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> Event:
        event = Event(
            event_id=str(uuid.uuid4()),
            run_id=self.run_id,
            timestamp=now_iso(),
            event_type=event_type,
            node_name=node_name,
            tool_name=tool_name,
            attempt=attempt,
            latency_ms=latency_ms,
            error_type=error_type,
            payload=payload,
            agent_version=self.agent_version,
        )
        self.events.append(event)
        return event