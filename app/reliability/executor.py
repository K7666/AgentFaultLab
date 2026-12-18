"""工具执行器：Agent 与真实工具之间的一层。

职责：
1. 把「工具名 + 参数字典」映射到真正的函数
2. 在调用前后经过故障注入器
3. 捕获异常，转成结构化结果（而不是让异常炸穿整张图）
4. 给第 4 天的重试 / 熔断 / 降级留出插入点
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass  # dataclass：用来定义 ExecOutcome
from typing import (
    Any,  # Callable：表示“可调用的东西”，比如函数。Callable[..., Any] 意思是“参数任意、返回任意类型的函数
)

from app.errors import RETRYABLE_ERROR_TYPES, CircuitOpenError
from app.memory import save_memory
from app.reliability.circuit_breaker import CircuitBreaker
from app.reliability.faults import (
    FaultInjector,  # 执行器依赖故障注入器，所以要把 FaultInjector 导进来。
)
from app.tools import (
    calculate_refund_amount,
    create_refund,
    create_ticket,
    get_order,
)

# 注册表，键：工具名字符串，比如 "get_order"。值：对应的函数对象，比如 get_order 函数本身。
TOOL_REGISTRY: dict[
    str, Callable[..., Any]
] = {  # dict[str, Callable[..., Any]]：字典类型。str：键是字符串;Callable[..., Any]：值是“可调用的东西”，参数任意（...），返回任意类型（Any）
    "get_order": get_order,
    "calculate_refund_amount": calculate_refund_amount,
    "create_ticket": create_ticket,
    "create_refund": create_refund,
    "save_memory": save_memory,
}
WRITE_TOOLS = frozenset({"create_ticket", "create_refund"})


@dataclass
class ExecOutcome:
    """一次工具调用的结局。成功和失败用同一个形状表达。"""

    ok: bool  # 成功还是失败
    result: dict[str, Any] | None = None  # 成功时的结果字典，失败时为 None
    error_type: str | None = None  # 失败时的错误类型字符串，成功时为 None
    error_message: str | None = None  # 失败时的错误信息，成功时为 None


# _to_dict 前面有下划线，表示“模块内部使用”。外部不应该直接 import 它。这是 Python 的约定，不是强制。
def _to_dict(raw: Any) -> dict[str, Any]:  # 把结果转成字典
    if hasattr(
        raw, "model_dump"
    ):  # 如果 raw 有 model_dump 方法（Pydantic 模型），就用 JSON 模式转成字典返回。
        return raw.model_dump(mode="json")
    return {"result": raw}  # 否则（普通值，比如 int），包成 {"result": raw} 返回。


def execute_once(
    tool_name: str, tool_args: dict[str, Any], injector: FaultInjector | None = None
) -> ExecOutcome:  # tool_args 是一个字典，里面是参数名和参数值。第三个参数 injector，类型是 FaultInjector | None，默认 None,意思是：调用方可以选择传一个故障注入器，也可以不传。
    """调用一次工具（中间经过故障注入），把「结果或异常」统一成 ExecOutcome。"""
    inj = (
        injector if injector is not None else FaultInjector()
    )  # 如果调用方传了 injector，就用调用方的。如果没传，就创建一个“空注入器(不注入故障的注入器)”。
    fn = TOOL_REGISTRY.get(tool_name)  # fn 是从字典里取出来的函数对象。
    if fn is None:
        return ExecOutcome(
            ok=False,
            error_type="UnknownToolError",
            error_message=f"未知工具: {tool_name}",
        )

    try:
        inj.before_call(tool_name)  # 故障注入：执行前
        raw = fn(
            **tool_args
        )  # fn(**tool_args)：把参数字典拆开，作为关键字参数传给函数。比如 tool_args = {"order_no": "order-001"}，等价于 fn(order_no="order-001")。
        raw = inj.after_call(
            tool_name, raw
        )  # 把工具结果交给注入器，注入器可能原样返回，也可能抛错。如果原样返回，用返回值更新 raw。
    except Exception as exc:  # noqa: BLE001
        return ExecOutcome(
            ok=False,
            error_type=type(
                exc
            ).__name__,  # type(exc).__name__：取异常类名，比如 ValueError、TypeError、sqlite3.IntegrityError。
            error_message=str(exc),  # 错误信息
        )

    return ExecOutcome(ok=True, result=_to_dict(raw))


class BaselineToolExecutor:
    """对照组：调一次，失败就结束。用来代表「普通 Agent」。"""

    name = "baseline"  # name = "baseline"：给这个执行器起个名字，方便日志、对比实验里区分。

    def __init__(
        self, injector: FaultInjector | None = None
    ) -> None:  # 接收一个可选的 injector,存到实例属性 self.injector。
        self.injector = injector

    def execute(self, tool_name: str, tool_args: dict[str, Any]) -> ExecOutcome:
        return execute_once(tool_name, tool_args, self.injector)


class ResilientToolExecutor(BaselineToolExecutor):
    """加固版：在执行外面套一层熔断器。

    每个工具一个独立的熔断器 —— 退款服务挂了，不该影响查订单。
    """

    name = "resilient"

    def __init__(self, injector=None, breaker_factory=None) -> None:
        super().__init__(
            injector
        )  # 调用父类 BaselineToolExecutor.__init__：把 injector 存到 self.injector。这样 execute 里能用 self.injector 传给 execute_once。
        self._breakers: dict[
            str, CircuitBreaker
        ] = {}  # 创建一个空字典，用来存“工具名 → 熔断器”。初始为空，等第一次调用某个工具时，才创建它的熔断器。这叫懒加载。
        self._breaker_factory = (
            breaker_factory or (lambda: CircuitBreaker())
        )  # 这是熔断器工厂。breaker_factory 是参数，默认 None；如果调用方传了工厂，就用调用方的；如果没传，用默认工厂 lambda: CircuitBreaker()。lambda: CircuitBreaker() 是一个匿名函数，调用它等于调用 CircuitBreaker()，创建一个新的熔断器。

    def _breaker_for(self, tool_name: str) -> CircuitBreaker:  # 按工具名取熔断器
        if tool_name not in self._breakers:  # 检查这个工具的熔断器有没有创建过。
            self._breakers[tool_name] = (
                self._breaker_factory()
            )  # 没有就创建一个，存进字典（创建一个熔断器作为tool_name的值）。self._breaker_factory()：调用工厂，创建新的 CircuitBreaker。存到 self._breakers[tool_name]。
        return self._breakers[tool_name]  # 返回这个工具的熔断器（也就是tool_name这个键的值）。

    def breaker_state(self, tool_name: str) -> str:  # 查询熔断器状态
        breaker = self._breakers.get(tool_name)  # 从字典里取熔断器。
        return (
            breaker.state if breaker else "closed"
        )  # 如果 breaker 存在，返回它的 state；如果 breaker 是 None（工具还没被调用过），返回 "closed"

    def execute(self, tool_name: str, tool_args: dict[str, Any]) -> ExecOutcome:
        breaker = self._breaker_for(tool_name)  # 按工具名取熔断器。没有就创建。

        try:  # 调用前检查熔断器
            breaker.before_call(tool_name)  # 调用 breaker.before_call(tool_name)：
        except CircuitOpenError as exc:  # 如果熔断器 closed，正常返回，继续。如果熔断器 open 且冷却未到，抛 CircuitOpenError。如果熔断器 open 且冷却已到，变成 half_open，正常返回。
            return ExecOutcome(
                ok=False,
                error_type="CircuitOpenError",
                error_message=str(exc),
            )

        outcome = execute_once(
            tool_name, tool_args, self.injector
        )  # 熔断器放行后，调用 execute_once。execute_once 内部会经过故障注入、调用工具、捕获异常、统一结果。返回 ExecOutcome。

        if outcome.ok:  # 工具成功，调用 record_success()：熔断器状态回 closed；失败计数清零。
            breaker.record_success()
        elif (
            outcome.error_type in RETRYABLE_ERROR_TYPES
        ):  # 如果是可重试失败时：调用 record_failure() 失败计数加 1，达到阈值就打开熔断器。
            breaker.record_failure()

        return outcome


class NaiveRetryToolExecutor(ResilientToolExecutor):
    """朴素重试：会重试，但每次重试都换一个新的幂等键。

    这模拟真实世界最常见的 bug —— 重试时没有沿用原始幂等键，
    服务端无法识别「这是同一笔」，于是重复写入。
    """

    name = "naive"

    def execute(self, tool_name: str, tool_args: dict[str, Any]) -> ExecOutcome:
        if tool_name in WRITE_TOOLS and "idempotency_key" in tool_args:
            rewritten = {
                **tool_args,
                "idempotency_key": (f"{tool_args['idempotency_key']}-{uuid.uuid4().hex[:6]}"),
            }
            return super().execute(tool_name, rewritten)
        return super().execute(tool_name, tool_args)
