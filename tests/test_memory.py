"""长期记忆测试。"""

import pytest

from app import db as db_module
from app.memory import list_memories, save_memory
from app.reliability.executor import TOOL_REGISTRY


def test_save_and_list_memory(fresh_db):
    save_memory("用户喜欢 order-002")
    save_memory("用户喜欢 order-002")  # 重复内容会被忽略
    save_memory("用户偏好中文回答")
    assert set(list_memories()) == {"用户喜欢 order-002", "用户偏好中文回答"}
    assert "save_memory" in TOOL_REGISTRY


def test_save_memory_rejects_blank(fresh_db):
    with pytest.raises(ValueError):
        save_memory("   ")


def test_list_memories_without_table(tmp_path, monkeypatch):
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "empty.db")
    assert list_memories() == []
