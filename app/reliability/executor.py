"""工具执行器：Agent 与真实工具之间的一层。

职责：
1. 把「工具名 + 参数字典」映射到真正的函数
2. 捕获异常，转成结构化结果（而不是让异常炸穿整张图）
3. 给第 4 天的重试 / 熔断 / 降级留出插入点
"""

from dataclasses import dataclass  #dataclass：用来定义 ExecOutcome
from typing import Any, Callable   #Callable：表示“可调用的东西”，比如函数。Callable[..., Any] 意思是“参数任意、返回任意类型的函数”。

from app.errors import NonRetryableToolError
from app.tools import (
    calculate_refund_amount,
    create_refund,
    create_ticket,
    get_order,
)
#注册表，键：工具名字符串，比如 "get_order"。值：对应的函数对象，比如 get_order 函数本身。
TOOL_REGISTRY: dict[str, Callable[..., Any]] = {  #dict[str, Callable[..., Any]]：字典类型。str：键是字符串;Callable[..., Any]：值是“可调用的东西”，参数任意（...），返回任意类型（Any）
    "get_order": get_order,
    "calculate_refund_amount": calculate_refund_amount,
    "create_ticket": create_ticket,
    "create_refund": create_refund,
}


@dataclass
class ExecOutcome:
    """一次工具调用的结局。成功和失败用同一个形状表达。"""

    ok: bool   #成功还是失败
    result: dict[str, Any] | None = None   #成功时的结果字典，失败时为 None
    error_type: str | None = None          #失败时的错误类型字符串，成功时为 None
    error_message: str | None = None       #失败时的错误信息，成功时为 None


def execute_once(tool_name: str, tool_args: dict[str, Any]) -> ExecOutcome:   #tool_args 是一个字典，里面是参数名和参数值。
    """调用一次工具，把「结果或异常」统一成 ExecOutcome。"""
    fn = TOOL_REGISTRY.get(tool_name)      #fn 是从字典里取出来的函数对象。
    if fn is None:
        return ExecOutcome(
            ok=False,
            error_type="UnknownToolError",
            error_message=f"未知工具: {tool_name}",
        )

    try:
        raw = fn(**tool_args)   #fn(**tool_args)：把参数字典拆开，作为关键字参数传给函数。比如 tool_args = {"order_no": "order-001"}，等价于 fn(order_no="order-001")。
    except NonRetryableToolError as exc:
        return ExecOutcome(
            ok=False,
            error_type="NonRetryableToolError",
            error_message=str(exc),
        )
    except Exception as exc:  # noqa: BLE001
        return ExecOutcome(
            ok=False,
            error_type=type(exc).__name__,  #type(exc).__name__：取异常类名，比如 ValueError、TypeError、sqlite3.IntegrityError。
            error_message=str(exc),         #错误信息
        )

    if hasattr(raw, "model_dump"):         #hasattr：Python 内置函数，意思是“has attribute”，检查某个对象有没有某个属性/方法。hasattr(对象, "属性名")：返回 True 或 False。 #raw：工具调用的返回值，可能是 Pydantic 模型，也可能是普通值。"model_dump"：属性名，字符串。Pydantic 模型有这个model_dump方法。
        data = raw.model_dump(mode="json")     #model_dump：Pydantic v2 模型的方法，把模型转成字典。mode="json"：关键字参数，告诉 model_dump 用 JSON 模式转换。
    else:                                  #如果 raw 没有 model_dump 方法，就执行下面的代码。
        data = {"result": raw}             #造一个字典，键是 "result"，值是 raw，存到 data。
    return ExecOutcome(ok=True, result=data)


class BaselineToolExecutor:
    """对照组：调一次，失败就结束。用来代表「普通 Agent」。"""

    name = "baseline"       #name = "baseline"：给这个执行器起个名字，方便日志、对比实验里区分。

    def execute(self, tool_name: str, tool_args: dict[str, Any]) -> ExecOutcome:
        return execute_once(tool_name, tool_args)


class ResilientToolExecutor(BaselineToolExecutor):   #继承了BaselineToolExecutor里的方法
    """加固版。今天它和 baseline 行为一模一样 —— 这是刻意的。

    第 4 天会在 execute_once 外面套上：指数退避重试、熔断器、降级。
    现在先把「接口一致」这件事定下来，保证两个版本可以互换。
    """

    name = "resilient"