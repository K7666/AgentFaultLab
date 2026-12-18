"""长期记忆与向量检索测试（测试环境强制使用哈希向量，避免加载大模型）。"""

import pytest

from app import db as db_module
from app.memory import add_memory, embed, get_embedder, list_memories, search_memories


def test_add_memory_is_isolated_by_user_and_deduped(fresh_db):
    add_memory("用户喜欢用中文回答", user_id="u1", kind="preference")
    add_memory("用户喜欢用中文回答", user_id="u1", kind="preference")
    add_memory("用户喜欢用中文回答", user_id="u2", kind="preference")
    assert len(list_memories(user_id="u1")) == 1
    assert len(list_memories(user_id="u2")) == 1


def test_memory_keeps_business_kind(fresh_db):
    add_memory("用户是 VIP 客户", user_id="u1", kind="profile")
    assert list_memories(user_id="u1") == [{"kind": "profile", "content": "用户是 VIP 客户"}]


def test_add_memory_rejects_blank(fresh_db):
    with pytest.raises(ValueError):
        add_memory("   ")


def test_search_memories_returns_most_relevant_first(fresh_db):
    add_memory("用户喜欢用中文回答", user_id="u1", kind="preference")
    add_memory("用户经常查询 order-002 的订单", user_id="u1")
    add_memory("用户在上海工作", user_id="u1")

    results = search_memories("我喜欢什么语言回答", user_id="u1", limit=2)
    assert results
    assert "中文" in results[0]["content"]

    order_results = search_memories("order-002 的订单", user_id="u1", limit=1)
    assert order_results
    assert "order-002" in order_results[0]["content"]


def test_search_memories_is_isolated_by_user(fresh_db):
    add_memory("用户喜欢中文回答", user_id="u1", kind="preference")
    add_memory("用户喜欢英文回答", user_id="u2", kind="preference")

    u1 = search_memories("中文回答", user_id="u1")
    u2 = search_memories("英文回答", user_id="u2")
    assert all("中文" in item["content"] for item in u1)
    assert all("英文" in item["content"] for item in u2)


def test_search_memories_empty_store(fresh_db):
    assert search_memories("订单", user_id="u1") == []


def test_hash_embedder_is_normalized_and_deterministic():
    embedder = get_embedder()
    assert embedder.name == "hash-256"  # 测试环境强制哈希向量
    vector = embed("订单 退款 order-001")
    assert len(vector) == 256
    assert vector == embed("订单 退款 order-001")
    assert abs(sum(value * value for value in vector) - 1.0) < 1e-6


def test_list_memories_without_table(tmp_path, monkeypatch):
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "empty.db")
    assert list_memories() == []
    assert search_memories("订单") == []


def test_old_memories_table_is_migrated(tmp_path, monkeypatch):
    import sqlite3

    path = tmp_path / "old.db"
    monkeypatch.setattr(db_module, "DB_PATH", path)
    conn = sqlite3.connect(path)
    conn.execute(
        "CREATE TABLE memories (id INTEGER PRIMARY KEY,"
        " content TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL)"
    )
    conn.commit()
    conn.close()

    db_module.init_db()

    conn = sqlite3.connect(path)
    try:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(memories)")}
        tables = {
            row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
    finally:
        conn.close()
    assert {"user_id", "kind", "embedding_json", "embedding_model"} <= columns
    assert "memories_legacy" in tables
