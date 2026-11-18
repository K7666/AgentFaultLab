"""工具层测试：正常路径 + 异常路径 + 幂等。"""

import pytest   #导入测试框架 pytest

from app import db as db_module  #导入 app 包里的 db 模块，并给它起别名 db_module。后面会用它来改 DB_PATH、调 init_db()、get_connection()
from app.errors import NonRetryableToolError   #导入前面定义过的“不可重试错误”，测试里要断言它被抛出。
from app.tools import (   #导入四个被测试的工具函数。
    calculate_refund_amount,
    create_refund,
    create_ticket,
    get_order,
)


@pytest.fixture   #@pytest.fixture 是 pytest 的装饰器，用来定义一个夹具（fixture）。夹具可以理解成“测试前的准备工作 + 测试后的清理工作”。
def fresh_db(tmp_path, monkeypatch):   #定义了一个叫 fresh_db 的夹具。tmp_path 是 pytest 内置的夹具，不需要你定义。它提供一个临时目录，每次测试都是新的，测试结束后 pytest 会清理。monkeypatch 也是 pytest 内置的夹具。它用来在测试期间临时修改某个对象的属性、方法或环境变量，测试结束后自动还原。
    """每个测试用一个全新的数据库文件，测试之间互不干扰。"""
    monkeypatch.setattr(db_module, "DB_PATH", tmp_path / "test.db")  #用monkeypatch来改数据库路径：把 app.db 模块里的 DB_PATH 临时改成 tmp_path / "test.db"。
    db_module.init_db()   #init_db() 是前面定义过的函数：建表 + 插入三条种子订单,因为 DB_PATH 已经被改成临时路径，所以 init_db() 会在临时目录里创建一个全新的 test.db，建好表，插入 order-001、order-002、order-003。
    return tmp_path / "test.db"   #把临时数据库路径返回给测试函数。

#函数名前面加 _ 是 Python 的约定，表示“内部使用”，不是测试函数。pytest 只认 test_ 开头的函数，所以 _ticket_count 不会被当成测试。
def _ticket_count() -> int:    #这个函数统计 tickets 表有多少行
    conn = db_module.get_connection()
    try:
        return conn.execute("SELECT COUNT(*) AS c FROM tickets").fetchone()["c"]
    finally:
        conn.close()


def _refund_count() -> int:    #这个函数统计 refunds 表有多少行
    conn = db_module.get_connection()
    try:
        return conn.execute("SELECT COUNT(*) AS c FROM refunds").fetchone()["c"]
    finally:
        conn.close()

#查已存在的订单;测试目的：正常查询能返回正确数据
def test_get_order_returns_seeded_order(fresh_db):   #测试函数只要在参数里写上 fresh_db：pytest 就会在运行这个测试之前，自动调用 fresh_db 这个函数，把它返回的值传给测试函数。这叫依赖注入：测试函数不用自己创建数据库，pytest 帮你准备好。
    order = get_order("order-001")
    assert order.order_no == "order-001"   #assert 是 Python 关键字，意思是“断言这里必须为真”。如果为假，测试失败。
    assert order.total_cents == 4990
    assert order.status == "paid"

#查不存在的订单;测试目的：订单不存在时，必须抛“不可重试错误”，而不是返回 None 或抛别的异常。
def test_get_order_missing_raises(fresh_db):
    with pytest.raises(NonRetryableToolError):  #pytest.raises(NonRetryableToolError)：断言“下面这段代码会抛出 NonRetryableToolError”。
        get_order("order-999")                  #with 在这里的作用是：把“被检查的代码”圈起来，让 pytest.raises 知道要检查哪一段。

#计算退款金额;测试目的：计算退款金额的函数能正确读到订单总额。
def test_calculate_refund_amount(fresh_db):
    assert calculate_refund_amount("order-002") == 12900

#计算不存在订单的退款金额;测试目的：异常路径一致，不会悄悄返回 0 或 None
def test_calculate_refund_amount_missing_order(fresh_db):
    with pytest.raises(NonRetryableToolError):
        calculate_refund_amount("order-999")

#开票幂等;测试目的：同一个幂等键重复调用，只产生一张工单，返回同一个工单号。
def test_create_ticket_is_idempotent(fresh_db):
    first = create_ticket("order-001", "耳机坏了", "key-ticket-1")
    second = create_ticket("order-001", "耳机坏了", "key-ticket-1")
    assert first.ticket_no == second.ticket_no   #断言两次返回的 ticket_no 相同
    assert _ticket_count() == 1                  #断言 tickets 表只有 1 行

#退款幂等;测试目的：同一个幂等键重复退款，只退一次
def test_create_refund_is_idempotent(fresh_db):
    first = create_refund("order-001", 4990, "key-refund-1")
    second = create_refund("order-001", 4990, "key-refund-1")
    assert first.refund_no == second.refund_no
    assert _refund_count() == 1

#退款金额超过总额;测试目的：超额退款被拒绝，且数据库没有多出记录。
def test_create_refund_rejects_amount_over_total(fresh_db):
    with pytest.raises(NonRetryableToolError):   #断言抛出 NonRetryableToolError
        create_refund("order-001", 99999, "key-refund-2")
    assert _refund_count() == 0       #断言 refunds 表 0 行

#退款金额非正数;测试目的：退款金额必须大于 0，0 和负数都被拒绝，且不留脏数据。
def test_create_refund_rejects_non_positive_amount(fresh_db):
    with pytest.raises(NonRetryableToolError):
        create_refund("order-001", 0, "key-refund-3")
    assert _refund_count() == 0