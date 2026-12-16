"""MCP 服务端：把四个工具按 MCP 协议暴露给任何 AI 客户端。"""

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError  # ToolError：MCP 协议自己的错误类型

from app.errors import (
    ToolError as DomainToolError,  # 从自己的 app.errors 导入 ToolError，但起别名 DomainToolError，表示“领域层的 ToolError”。
)
from app.models import (  # 导入三个 Pydantic 模型，用作工具返回值的类型标注。MCP 会根据这些类型生成工具的输出结构说明。
    Order,
    Refund,
    Ticket,
)
from app.tools import (  # 导入四个领域工具函数。
    calculate_refund_amount,
    create_refund,
    create_ticket,
    get_order,
)

mcp = MCPServer(
    "agent-fault-lab", version="0.1.0"
)  # 创建一个 MCP 服务端实例;"agent-fault-lab"：服务名;rsion="0.1.0"：版本号。


def _call(
    fn, *args
):  # 异常翻译器;它解决的问题是：领域层和 MCP 层使用不同的异常类型，需要翻译。fn：要调用的函数，比如 get_order。*args：可变参数，把后面所有位置参数收集成一个元组。例：fn = create_refund,args = ("order-001", 4990, "key-1")
    """调用领域工具，并把领域异常翻译成 MCP 的错误类型。"""
    try:
        return fn(
            *args
        )  # fn(*args) 的意思是把 args 元组拆开，作为位置参数传给 fn;等价于：fn(args[0], args[1], ...)
    except (
        DomainToolError
    ) as exc:  # 捕获领域层的 ToolError 及其子类（包括 NonRetryableToolError），异常对象保存到 exc。
        raise ToolError(
            str(exc)
        ) from exc  # raise ToolError(str(exc))：抛出一个 MCP 的 ToolError，消息用领域异常的文字。from exc：把原异常 exc 作为“原因”挂在新异常上。这是 Python 的异常链写法。意思是：抛出新的 ToolError，同时记录“它是由 exc 引起的”。


# 为什么要翻译:领域工具抛的是：NonRetryableToolError("订单不存在: order-999")但 MCP 客户端只认识 MCP 协议的 ToolError。如果直接把领域异常抛出去，MCP 框架可能不知道怎么处理，客户端也拿不到标准错误。
# 所以 _call 做的是：领域异常 NonRetryableToolError
#                                ↓ 翻译
#                          MCP 异常 ToolError
# 这样客户端收到的就是标准的 MCP 工具错误。
@mcp.tool(name="get_order")
def mcp_get_order(order_no: str) -> Order:
    """按订单号查询订单。只读操作，不会改动任何数据。"""
    return _call(get_order, order_no)


@mcp.tool(name="calculate_refund_amount")
def mcp_calculate_refund_amount(order_no: str) -> int:
    """计算这笔订单最多能退多少钱（整数，单位：分）。只读。"""
    return _call(calculate_refund_amount, order_no)


@mcp.tool(name="create_ticket")
def mcp_create_ticket(order_no: str, reason: str, idempotency_key: str) -> Ticket:
    """开一张售后工单。有副作用，必须传幂等键。"""
    return _call(create_ticket, order_no, reason, idempotency_key)


@mcp.tool(name="create_refund")
def mcp_create_refund(order_no: str, amount_cents: int, idempotency_key: str) -> Refund:
    """发起退款。有副作用，会真的扣钱，必须传幂等键。"""
    return _call(create_refund, order_no, amount_cents, idempotency_key)


if __name__ == "__main__":
    mcp.run()

# 这段代码创建一个 MCP 服务端，把四个领域工具用 @mcp.tool 注册成 MCP 工具；_call 负责调用领域函数并把领域异常翻译成 MCP 的 ToolError；
