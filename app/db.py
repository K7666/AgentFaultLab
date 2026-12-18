"""数据库层：建表、取连接、灌入模拟数据。"""

import os
import sqlite3
from pathlib import Path

DB_PATH = Path(
    os.environ.get("AGENTFAULT_DB")  # 去环境变量里找 AGENTFAULT_DB 这个键的值。
    or (
        Path(__file__).resolve().parent.parent / "data" / "agent_fault_lab.db"
    )  # 这就是原来的默认路径，指向项目里的真实数据库。
)  # or:左边为真，就返回左边；左边为假（None、空字符串等），就返回右边。

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    id          INTEGER PRIMARY KEY,
    order_no    TEXT    NOT NULL UNIQUE,
    customer_id TEXT    NOT NULL,
    status      TEXT    NOT NULL,
    total_cents INTEGER NOT NULL,
    currency    TEXT    NOT NULL DEFAULT 'CNY',
    created_at  TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS tickets (
    id              INTEGER PRIMARY KEY,
    ticket_no       TEXT    NOT NULL UNIQUE,
    order_id        INTEGER NOT NULL REFERENCES orders(id),
    reason          TEXT    NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'open',
    idempotency_key TEXT    UNIQUE,
    created_at      TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS refunds (
    id              INTEGER PRIMARY KEY,
    refund_no       TEXT    NOT NULL UNIQUE,
    order_id        INTEGER NOT NULL REFERENCES orders(id),
    amount_cents    INTEGER NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'succeeded',
    idempotency_key TEXT    UNIQUE,
    created_at      TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    event_id       TEXT PRIMARY KEY,
    run_id         TEXT    NOT NULL,
    timestamp      TEXT    NOT NULL,
    event_type     TEXT    NOT NULL,
    node_name      TEXT,
    tool_name      TEXT,
    attempt        INTEGER,
    latency_ms     INTEGER,
    error_type     TEXT,
    payload_json   TEXT,
    agent_version  TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id);

CREATE TABLE IF NOT EXISTS memories (
    id               INTEGER PRIMARY KEY,
    user_id          TEXT    NOT NULL DEFAULT 'default',
    kind             TEXT    NOT NULL DEFAULT 'fact',
    content          TEXT    NOT NULL,
    embedding_json   TEXT    NOT NULL,
    embedding_model  TEXT    NOT NULL,
    source_thread_id TEXT,
    created_at       TEXT    NOT NULL,
    updated_at       TEXT    NOT NULL,
    UNIQUE(user_id, content)
);
"""

SEED_ORDERS = [
    ("order-001", "cust-001", "paid", 4990),
    ("order-002", "cust-002", "shipped", 12900),
    ("order-003", "cust-003", "delivered", 800),
]


def get_connection() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(
        parents=True, exist_ok=True
    )  # .mkdir()：创建目录；parents=True：如果上级目录也不存在，就一起创建；exist_ok=True：如果目录已经存在，不要报错
    conn = sqlite3.connect(DB_PATH)  # sqlite3.connect(DB_PATH)：打开或创建 DB_PATH 指向的数据库文件
    conn.row_factory = sqlite3.Row  # 默认情况下，SQLite 查询出来的一行可能是一个普通元组。设置成 sqlite3.Row 后，行对象可以像字典一样按列名访问
    conn.execute("PRAGMA foreign_keys = ON")  # 打开外键约束
    return conn


def _migrate_memories(conn: sqlite3.Connection) -> None:
    """兼容旧数据库：旧 memories 表没有用户/类型/模型字段时，备份后重建。"""
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(memories)")}
    if not columns:
        return
    if {"user_id", "kind", "embedding_model"} <= columns:
        return
    conn.execute("DROP TABLE IF EXISTS memories_legacy")
    conn.execute("ALTER TABLE memories RENAME TO memories_legacy")
    conn.executescript(SCHEMA)


def init_db() -> None:
    conn = get_connection()
    try:
        conn.executescript(SCHEMA)  # executescript 可以一次执行多条 SQL
        _migrate_memories(conn)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_memories_user ON memories(user_id)")
        conn.executemany(  # 用 executemany 批量插入 SEED_ORDERS 里的三条订单。
            "INSERT OR IGNORE INTO orders"
            " (order_no, customer_id, status, total_cents, created_at)"
            " VALUES (?, ?, ?, ?, datetime('now'))",
            SEED_ORDERS,
        )
        conn.commit()  # 在 SQLite 里，插入、修改、删除数据后，需要 commit() 才会真正保存到数据库文件
    finally:
        conn.close()


if __name__ == "__main__":
    init_db()
    conn = get_connection()
    for row in conn.execute("SELECT id, order_no, status, total_cents FROM orders"):
        print(dict(row))
    conn.close()
