"""长期记忆：按用户隔离的向量记忆（真实中文 embedding + 哈希兜底）。

- 默认使用 BAAI/bge-small-zh-v1.5（fastembed，本地 ONNX 推理）
- 可用 AGENT_EMBEDDING_MODE=hash 切换到离线哈希向量（测试/CI）
- 每条记忆带 user_id 和 kind（profile/preference/issue/commitment/constraint/fact）
- 写入时做语义去重；检索时按用户过滤、按相似度取 top-K
"""

import hashlib
import json
import logging
import math
import os
import re
import sqlite3
from collections import Counter
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from app.db import get_connection

load_dotenv()

logger = logging.getLogger(__name__)

MEMORY_KINDS = ("profile", "preference", "issue", "commitment", "constraint", "fact")
MEMORY_KIND_LABELS = {
    "profile": "用户画像",
    "preference": "偏好",
    "issue": "未解决问题",
    "commitment": "已承诺事项",
    "constraint": "约束",
    "fact": "事实",
}

HASH_DIM = 256
_WORD_RE = re.compile(r"[A-Za-z0-9_]+")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_CACHE_DIR = _PROJECT_ROOT / "fastembed_cache"


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _normalize(vector: list[float]) -> list[float]:
    norm = math.sqrt(sum(value * value for value in vector))
    if norm == 0:
        return vector
    return [value / norm for value in vector]


def _cosine(left: list[float], right: list[float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=False))


def _tokens(text: str) -> list[str]:
    """哈希兜底用的分词：英文单词 + 中文单字 + 中文双字。"""
    lowered = text.lower()
    tokens = _WORD_RE.findall(lowered)
    cjk = _CJK_RE.findall(text)
    tokens.extend(cjk)
    tokens.extend(a + b for a, b in zip(cjk, cjk[1:], strict=False))
    return tokens


class HashEmbedder:
    """离线哈希向量：快、确定、无依赖，但只反映字面重合，不具备语义能力。"""

    name = "hash-256"
    dim = HASH_DIM
    min_score = 0.0
    dedupe_threshold = 0.98

    def embed(self, text: str) -> list[float]:
        vector = [0.0] * HASH_DIM
        counts = Counter(_tokens(text))
        for token, count in counts.items():
            digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
            index = int.from_bytes(digest[:4], "little") % HASH_DIM
            sign = 1.0 if digest[4] & 1 else -1.0
            vector[index] += sign * (1.0 + math.log(count))
        return _normalize(vector)


class FastEmbedder:
    """真正的中文语义向量模型（BGE small zh，本地 ONNX 推理）。"""

    min_score = 0.5
    dedupe_threshold = 0.92

    def __init__(self, model_name: str | None = None, cache_dir: str | None = None) -> None:
        os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
        os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
        from fastembed import TextEmbedding

        self.name = model_name or os.environ.get("AGENT_EMBEDDING_MODEL", "BAAI/bge-small-zh-v1.5")
        cache = cache_dir or os.environ.get("AGENT_EMBEDDING_CACHE_DIR", str(_DEFAULT_CACHE_DIR))
        self._model = TextEmbedding(model_name=self.name, cache_dir=cache)
        probe = next(iter(self._model.embed(["测试"])))
        self.dim = len(probe)

    def embed(self, text: str) -> list[float]:
        vector = next(iter(self._model.embed([text])))
        return _normalize([float(value) for value in vector])


@lru_cache(maxsize=1)
def get_embedder() -> FastEmbedder | HashEmbedder:
    """选择 embedding 后端：默认 bge（真实中文模型），可切 hash。"""
    mode = os.environ.get("AGENT_EMBEDDING_MODE", "bge").lower()
    if mode == "hash":
        return HashEmbedder()
    if mode == "bge":
        try:
            return FastEmbedder()
        except Exception:  # noqa: BLE001 - 模型不可用时降级，主流程继续
            logger.exception("中文 embedding 模型加载失败，降级为哈希向量")
            return HashEmbedder()
    raise ValueError(f"未知的 embedding 模式: {mode!r}（可用: bge / hash）")


def embed(text: str) -> list[float]:
    return get_embedder().embed(text)


def _normalize_kind(kind: str) -> str:
    return kind if kind in MEMORY_KINDS else "fact"


def add_memory(
    content: str,
    user_id: str = "default",
    kind: str = "fact",
    thread_id: str | None = None,
) -> None:
    """写入一条记忆：同一用户内语义相近的记忆会被合并，不无限堆积。"""
    text = content.strip()
    if not text:
        raise ValueError("记忆内容不能为空")
    kind = _normalize_kind(kind)

    embedder = get_embedder()
    vector = embedder.embed(text)
    vector_json = json.dumps(vector)
    now = _now()

    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT id, embedding_json FROM memories WHERE user_id = ? AND embedding_model = ?",
            (user_id, embedder.name),
        ).fetchall()

        best_id: int | None = None
        best_score = -1.0
        for row in rows:
            raw = row["embedding_json"]
            if not raw:
                continue
            try:
                existing = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if len(existing) != len(vector):
                continue
            score = _cosine(vector, [float(value) for value in existing])
            if score > best_score:
                best_score = score
                best_id = row["id"]

        if best_id is not None and best_score >= embedder.dedupe_threshold:
            conn.execute(
                "UPDATE memories SET kind = ?, content = ?, embedding_json = ?,"
                " source_thread_id = ?, updated_at = ? WHERE id = ?",
                (kind, text, vector_json, thread_id, now, best_id),
            )
        else:
            conn.execute(
                "INSERT INTO memories"
                " (user_id, kind, content, embedding_json, embedding_model,"
                "  source_thread_id, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(user_id, content) DO UPDATE SET"
                " kind = excluded.kind,"
                " embedding_json = excluded.embedding_json,"
                " embedding_model = excluded.embedding_model,"
                " source_thread_id = excluded.source_thread_id,"
                " updated_at = excluded.updated_at",
                (user_id, kind, text, vector_json, embedder.name, thread_id, now, now),
            )
        conn.commit()
    finally:
        conn.close()


def search_memories(
    query: str,
    user_id: str = "default",
    limit: int = 3,
    kinds: tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    """按与当前问题的语义相似度，返回该用户最相关的长期记忆。"""
    try:
        conn = get_connection()
    except sqlite3.OperationalError:
        return []
    try:
        try:
            rows = conn.execute(
                "SELECT kind, content, embedding_json, embedding_model FROM memories"
                " WHERE user_id = ? ORDER BY id DESC",
                (user_id,),
            ).fetchall()
        except sqlite3.OperationalError:
            return []
    finally:
        conn.close()

    if not rows:
        return []

    embedder = get_embedder()
    try:
        query_vector = embedder.embed(query)
    except Exception:  # noqa: BLE001 - 检索失败时按“没有命中”处理
        logger.exception("记忆检索 embedding 失败，本轮不注入记忆")
        return []
    if not any(query_vector):
        return []

    scored: list[dict[str, Any]] = []
    for row in rows:
        if row["embedding_model"] != embedder.name:
            continue
        if kinds is not None and row["kind"] not in kinds:
            continue
        raw = row["embedding_json"]
        if not raw:
            continue
        try:
            vector = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if len(vector) != len(query_vector):
            continue
        score = _cosine(query_vector, [float(value) for value in vector])
        if score > embedder.min_score:
            scored.append({"kind": row["kind"], "content": row["content"], "score": score})

    scored.sort(key=lambda item: item["score"], reverse=True)
    return scored[:limit]


def list_memories(user_id: str = "default", limit: int = 50) -> list[dict[str, str]]:
    """列出某个用户最近的长期记忆（给调试/展示用）。"""
    try:
        conn = get_connection()
    except sqlite3.OperationalError:
        return []
    try:
        try:
            rows = conn.execute(
                "SELECT kind, content FROM memories WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        except sqlite3.OperationalError:
            return []
    finally:
        conn.close()
    return [{"kind": row["kind"], "content": row["content"]} for row in rows]
