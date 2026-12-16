"""MCP 集成测试：真的启动子进程、走协议、调用工具。"""

import asyncio

from app import db as db_module
from app.mcp_client import connect


# 测试服务端到底暴露了哪四个工具
def test_mcp_exposes_four_tools(fresh_db):
    async def scenario():
        async with connect(fresh_db) as client:
            tools = await client.list_tools()
            return sorted(t.name for t in tools.tools)

    assert asyncio.run(scenario()) == [
        "calculate_refund_amount",
        "create_refund",
        "create_ticket",
        "get_order",
    ]


# 测试通过 MCP 查订单，能拿到数据
def test_mcp_get_order_returns_data(fresh_db):
    async def scenario():
        async with connect(fresh_db) as client:
            return await client.call_tool("get_order", {"order_no": "order-001"})

    result = asyncio.run(scenario())
    assert result.is_error is False  # 断言没有报错
    assert result.structured_content["total_cents"] == 4990  # 断言返回的结构化数据里，金额是 4990。


# 测试错误通过 MCP 协议返回，而不是直接抛异常
def test_mcp_error_is_reported_not_raised(fresh_db):
    async def scenario():
        async with connect(fresh_db) as client:
            return await client.call_tool("get_order", {"order_no": "order-999"})

    result = asyncio.run(scenario())
    assert result.is_error is True  # is_error is True表示“工具执行出错了”。
    assert (
        "订单不存在" in result.content[0].text
    )  # 错误信息在 result.content[0].text 里，包含“订单不存在”。


# 测试通过 MCP 调两次退款，幂等只写一行
def test_mcp_create_refund_is_idempotent(fresh_db):
    args = {
        "order_no": "order-001",
        "amount_cents": 100,
        "idempotency_key": "mcp-key-1",
    }

    async def scenario():
        async with connect(fresh_db) as client:
            first = await client.call_tool("create_refund", args)
            second = await client.call_tool("create_refund", args)
            return first, second

    first, second = asyncio.run(scenario())
    assert first.structured_content["refund_no"] == second.structured_content["refund_no"]

    conn = db_module.get_connection()
    try:
        count = conn.execute("SELECT COUNT(*) AS c FROM refunds").fetchone()["c"]
    finally:
        conn.close()
    assert count == 1
