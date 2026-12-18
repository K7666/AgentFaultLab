"""长期记忆：自动提取的用户事实/偏好，用轻量向量检索。

存储：单独的 memories 表（内容 + 向量 + 来源会话）。
检索：把文本切成 英文单词 / 中文单字 / 中文双字 后哈希成固定维度向量，
      用余弦相似度找与当前问题最相关的记忆。向量计算不依赖外部模型。
"""

import hashlib
import json
import math
import re
import sqlite3
from collections import Counter
from datetime import UTC, datetime

from app.db import get_connection

EMBED_DIM = 256
_WORD_RE = re.compile(r"[A-Za-z0-9_]+")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _tokens(text: str) -> list[str]:
    """英文按单词切，中文切成单字和相邻双字（中文短词也能匹配）。"""
    lowered = text.lower()
    tokens = _WORD_RE.findall(lowered)
    cjk = _CJK_RE.findall(text)
    tokens.extend(cjk)
    tokens.extend(a + b for a, b in zip(cjk, cjk[1:], strict=False))
    return tokens


def embed(text: str) -> list[float]:
    """把文本变成 256 维向量（哈希技巧）；相似文本方向接近。"""
    vector = [0.0] * EMBED_DIM
    counts = Counter(_tokens(text))
    for token, count in counts.items():
        digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        index = int.from_bytes(digest[:4], "little") % EMBED_DIM
        sign = 1.0 if digest[4] & 1 else -1.0
        vector[index] += sign * (1.0 + math.log(count))
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0:
        return vector
    return [value / norm for value in vector]


def _cosine(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=False))


def add_memory(content: str, thread_id: str | None = None) -> None:
    """写入一条长期记忆；完全相同的文本更新已有记录，不重复插入。"""
    text = content.strip()
    if not text:
        raise ValueError("记忆内容不能为空")

    vector = json.dumps(embed(text))
    now = _now()
    conn = get_connection()
    try:
        conn.execute(
            "INSERT INTO memories"
            " (content, embedding_json, source_thread_id, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(content) DO UPDATE SET"
            " embedding_json = excluded.embedding_json,"
            " source_thread_id = excluded.source_thread_id,"
            " updated_at = excluded.updated_at",
            (text, vector, thread_id, now, now),
        )
        conn.commit()
    finally:
        conn.close()


def search_memories(query: str, limit: int = 5) -> list[tuple[str, float]]:
    """按与当前问题的向量相似度，返回最相关的长期记忆。"""
    query_vector = embed(query)
    if not any(query_vector):
        return []

    try:
        conn = get_connection()
    except sqlite3.OperationalError:
        return []
    try:
        try:
            rows = conn.execute(
                "SELECT content, embedding_json FROM memories ORDER BY id DESC"
            ).fetchall()
        except sqlite3.OperationalError:
            return []
    finally:
        conn.close()

    scored: list[tuple[str, float]] = []
    for row in rows:
        raw = row["embedding_json"]
        if not raw:
            continue
        try:
            vector = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if len(vector) != EMBED_DIM:
            continue
        score = _cosine(query_vector, vector)
        if score > 0:
            scored.append((row["content"], score))

    scored.sort(key=lambda item: item[1], reverse=True)
    return scored[:limit]


def list_memories(limit: int = 50) -> list[str]:
    """列出最近的长期记忆（给调试/展示用）。"""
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
