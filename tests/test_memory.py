"""长期记忆与向量检索测试。"""

import pytest

from app import db as db_module
from app.memory import add_memory, embed, list_memories, search_memories


def test_add_memory_dedupes_and_lists(fresh_db):
    add_memory("用户喜欢用中文回答")
    add_memory("用户喜欢用中文回答")
    add_memory("用户经常查询 order-002 的订单")
    assert len(list_memories()) == 2


def test_add_memory_rejects_blank(fresh_db):
    with pytest.raises(ValueError):
        add_memory("   ")


def test_search_memories_returns_most_relevant_first(fresh_db):
    add_memory("用户喜欢用中文回答")
    add_memory("用户经常查询 order-002 的订单")
    add_memory("用户在上海工作")

    results = search_memories("我喜欢什么语言回答", limit=2)
    assert results
    assert "中文" in results[0][0]

    order_results = search_memories("order-002 的订单", limit=1)
    assert order_results
    assert "order-002" in order_results[0][0]


def test_search_memories_empty_store(fresh_db):
    assert search_memories("订单") == []


def test_embed_is_normalized_and_deterministic():
    vector = embed("订单 退款 order-001")
    assert len(vector) == 256
    assert vector == embed("订单 退款 order-001")
    assert abs(sum(value * value for value in vector) - 1.0) < 1e-6


def test_list_memories_without_table(tmp_path, monkeypatch):
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "empty.db")
    assert list_memories() == []
    assert search_memories("订单") == []
