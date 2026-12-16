"""事件存储：写进 SQLite，按 run_id 读回来。"""

import json  # 来把 payload 字典序列化成 JSON 字符串，以及反序列化回来。

from app.db import get_connection  # 获取 SQLite 连接，前面数据库层定义过。
from app.observability.events import Event  # 事件模型


class EventStore:
    """事件仓库。每次操作自己开关连接，避免长连接持有。"""

    def append_many(self, events: list[Event]) -> int:
        if not events:  # 如果传进来的是空列表，不用连数据库，直接返回 0
            return 0
        conn = get_connection()
        try:
            conn.executemany(  # executemany：批量插入
                "INSERT INTO events (event_id, run_id, timestamp, event_type,"
                " node_name, tool_name, attempt, latency_ms, error_type,"
                " payload_json, agent_version)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [  # executemany(sql, 参数列表) 的意思是：对参数列表里的每一组值，都执行一次这条 SQL。
                    (
                        e.event_id,
                        e.run_id,
                        e.timestamp,
                        e.event_type,
                        e.node_name,
                        e.tool_name,
                        e.attempt,
                        e.latency_ms,
                        e.error_type,
                        json.dumps(e.payload, ensure_ascii=False)
                        if e.payload is not None
                        else None,
                        e.agent_version,
                    )
                    for e in events
                ],
            )
            conn.commit()  # commit()：提交事务，真正写入数据库。
            return len(events)  # 返回写入的事件数量。调用方可以用它确认“写了几条”。
        finally:
            conn.close()  # 不管成功还是失败，连接都关闭。

    def list_by_run(self, run_id: str) -> list[Event]:
        """按 run_id 取出完整轨迹，按发生顺序排好。"""
        conn = get_connection()
        try:
            rows = conn.execute(
                "SELECT * FROM events WHERE run_id = ? ORDER BY timestamp, rowid",
                (run_id,),  # 给 ? 传参的单元素元组。逗号不能少。
            ).fetchall()  # 取查询结果的所有行，返回列表。
        finally:
            conn.close()
        return [
            self._row_to_event(row) for row in rows
        ]  # 对每一行 row，调用 _row_to_event(row) 转成 Event 对象，收集成列表返回。

    @staticmethod  # 表示这是静态方法。(静态方法的特点：不需要 self 参数；不依赖实例状态；可以通过类调用：EventStore._row_to_event(row)；也可以通过实例调用：self._row_to_event(row)。)
    def _row_to_event(row) -> Event:
        payload_raw = row["payload_json"]  # 单独取出来，因为下面要判断它是否为 None。
        return Event(
            event_id=row["event_id"],
            run_id=row["run_id"],
            timestamp=row["timestamp"],
            event_type=row["event_type"],
            node_name=row["node_name"],
            tool_name=row["tool_name"],
            attempt=row["attempt"],
            latency_ms=row["latency_ms"],
            error_type=row["error_type"],
            payload=json.loads(payload_raw) if payload_raw else None,
            agent_version=row["agent_version"],
        )
