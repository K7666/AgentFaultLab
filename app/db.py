"""数据库层：建表、取连接、灌入模拟数据。"""

import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "agent_fault_lab.db"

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
"""

SEED_ORDERS = [
    ("order-001", "cust-001", "paid", 4990),
    ("order-002", "cust-002", "shipped", 12900),
    ("order-003", "cust-003", "delivered", 800),
]


def get_connection() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    conn = get_connection()
    try:
        conn.executescript(SCHEMA)
        conn.executemany(
            "INSERT OR IGNORE INTO orders"
            " (order_no, customer_id, status, total_cents, created_at)"
            " VALUES (?, ?, ?, ?, datetime('now'))",
            SEED_ORDERS,
        )
        conn.commit()
    finally:
        conn.close()


if __name__ == "__main__":
    init_db()
    conn = get_connection()
    for row in conn.execute("SELECT id, order_no, status, total_cents FROM orders"):
        print(dict(row))
    conn.close()