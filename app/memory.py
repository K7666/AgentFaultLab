"""长期记忆：保存用户告诉过我们的事实或偏好，供以后每次对话参考。"""

import sqlite3
from datetime import UTC, datetime

from app.db import get_connection


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def save_memory(content: str) -> dict[str, object]:
    """保存一条长期记忆；内容重复时不会重复保存。"""
    text = content.strip()
    if not text:
        raise ValueError("记忆内容不能为空")

    conn = get_connection()
    try:
        conn.execute(
            "INSERT OR IGNORE INTO memories (content, created_at) VALUES (?, ?)",
            (text, _now()),
        )
        conn.commit()
    finally:
        conn.close()
    return {"saved": True, "content": text}


def list_memories(limit: int = 20) -> list[str]:
    """取出最近的长期记忆；表还没建好时返回空列表（避免模型调用被数据库问题打断）。"""
    try:
        conn = get_connection()
    except sqlite3.OperationalError:
        return []
    try:
        try:
            rows = conn.execute(
                "SELECT content FROM memories ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        except sqlite3.OperationalError:
            return []
    finally:
        conn.close()
    return [row["content"] for row in rows]
