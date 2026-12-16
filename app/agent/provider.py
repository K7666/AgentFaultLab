"""Provider：把「用户请求」翻译成「工具调用」。

目前只有 mock 模式：按命令格式解析，结果完全确定，不联网、不花钱。
llm 模式留了接口，第 6 天可选实现。
"""

import os
from dataclasses import dataclass  # 导入 dataclass 装饰器，用来快速定义“数据类”。
from typing import Any


@dataclass  # @dataclass 是 Python 标准库提供的装饰器。加在类上，Python 会自动帮你生成：__init__：构造函数；__repr__：打印时的字符串表示；__eq__：比较两个对象是否相等
class ToolCall:
    """一次工具调用的决定：调谁、传什么。"""

    tool_name: str
    tool_args: dict[str, Any]


class MockProvider:
    """确定性的「模型」：只看第一个词决定调哪个工具。

    请求格式（命令式，不是自然语言）：
        get_order order-001
        calculate_refund_amount order-001
        create_ticket order-001 耳机坏了 ticket-key-1
        create_refund order-001 100 refund-key-1
    """

    def plan(self, user_request: str) -> ToolCall:
        tokens = user_request.strip().split()  # .strip()：去掉首尾空白；.split()：按空白字符（空格、制表符、换行）拆成列表。# 结果：["get_order", "order-001"]
        if not tokens:
            raise ValueError("请求为空")

        name, rest = tokens[0], tokens[1:]

        if name == "get_order" and len(rest) == 1:
            return ToolCall(name, {"order_no": rest[0]})
        if name == "calculate_refund_amount" and len(rest) == 1:
            return ToolCall(name, {"order_no": rest[0]})
        if name == "create_ticket" and len(rest) == 3:
            return ToolCall(
                name,
                {"order_no": rest[0], "reason": rest[1], "idempotency_key": rest[2]},
            )
        if name == "create_refund" and len(rest) == 3:
            return ToolCall(
                name,
                {
                    "order_no": rest[0],
                    "amount_cents": int(rest[1]),
                    "idempotency_key": rest[2],
                },
            )
        raise ValueError(
            f"无法解析的请求: {user_request!r}"
        )  #!r 表示用 repr() 格式化。效果是字符串带引号，方便看出首尾空格。


def get_provider() -> MockProvider:
    """按环境变量选 Provider。默认 mock，保证无密钥也能跑完所有测试。"""
    mode = os.environ.get(
        "AGENT_MODEL_MODE", "mock"
    ).lower()  # 读环境变量 AGENT_MODEL_MODE 如果设置了，返回它的值。如果没设置，返回默认值 "mock"。.lower()：转成小写
    if mode == "mock":
        return MockProvider()
    raise NotImplementedError(f"模式 {mode!r} 尚未实现（llm 模式是第 6 天的加分项）")
