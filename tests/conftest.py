"""pytest 共享夹具：所有测试文件都能直接用 fresh_db。"""

import pytest

from app import db as db_module


@pytest.fixture  # @pytest.fixture 是 pytest 的装饰器，用来定义一个夹具（fixture）。夹具可以理解成“测试前的准备工作 + 测试后的清理工作”。
def fresh_db(
    tmp_path, monkeypatch
):  # 定义了一个叫 fresh_db 的夹具。tmp_path 是 pytest 内置的夹具，不需要你定义。它提供一个临时目录，每次测试都是新的，测试结束后 pytest 会清理。monkeypatch 也是 pytest 内置的夹具。它用来在测试期间临时修改某个对象的属性、方法或环境变量，测试结束后自动还原。
    """每个测试用一个全新的数据库文件，测试之间互不干扰。"""
    monkeypatch.setattr(
        db_module, "DB_PATH", tmp_path / "test.db"
    )  # 用monkeypatch来改数据库路径：把 app.db 模块里的 DB_PATH 临时改成 tmp_path / "test.db"。（只改当前这个 Python 进程的内存。它改不了别的进程，也改不了磁盘上的文件）
    db_module.init_db()  # init_db() 是前面定义过的函数：建表 + 插入三条种子订单,因为 DB_PATH 已经被改成临时路径，所以 init_db() 会在临时目录里创建一个全新的 test.db，建好表，插入 order-001、order-002、order-003。
    return tmp_path / "test.db"  # 把临时数据库路径返回给测试函数。


@pytest.fixture(autouse=True)
def force_mock_provider(monkeypatch):
    """所有测试一律用 mock 模型：不联网、不花钱、结果确定。"""
    monkeypatch.setenv("AGENT_MODEL_MODE", "mock")


@pytest.fixture(autouse=True)
def force_hash_embeddings(monkeypatch):
    """测试一律用哈希向量：不加载 90MB 模型，速度快且结果稳定。生产默认用 bge。"""
    monkeypatch.setenv("AGENT_EMBEDDING_MODE", "hash")
