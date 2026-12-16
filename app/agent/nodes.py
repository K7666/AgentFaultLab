"""图的五个节点。每个节点只做一件事，只返回它改动的字段。"""

import time
from typing import Any

from app.agent.provider import get_provider
from app.agent.state import AgentState
from app.errors import RETRYABLE_ERROR_TYPES
from app.reliability.executor import TOOL_REGISTRY

DEGRADABLE_ERROR_TYPES = frozenset({"RetryableToolError", "CircuitOpenError"})
READ_ONLY_TOOLS = frozenset(
    {"get_order", "calculate_refund_amount"}
)  # 一个不可变集合，装了两个只读工具的名字。


def understand_request(state: AgentState) -> dict[str, Any]:
    """理解：把用户请求解析成一次工具调用。"""
    try:
        call = get_provider().plan(state["user_request"])
    except ValueError as exc:  # Provider 的 plan 在请求格式不对时抛 ValueError
        return {
            "error_type": "NonRetryableToolError",
            "error_message": f"无法理解请求: {exc}",
        }
    return {
        "intent": call.tool_name,
        "tool_name": call.tool_name,
        "tool_args": call.tool_args,
    }


def prepare_tool_call(state: AgentState) -> dict[str, Any]:
    """准备：检查工具是否存在。前面已经失败就什么也不做。"""
    if state["error_type"] is not None:
        return {}
    if state["tool_name"] not in TOOL_REGISTRY:
        return {
            "error_type": "UnknownToolError",
            "error_message": f"未知工具: {state['tool_name']}",
        }
    return {}


def make_execute_tool(
    executor, recorder=None
):  # 在此项目里，执行器有两类：BaselineToolExecutor：调一次，失败就结束；ResilientToolExecutor：带重试、熔断、降级。所以 executor 可以是其中任何一个。只要它有 execute 方法，就能传进来。
    """执行：调一次工具。用工厂是为了把执行器注入进来。"""  # recorder：事件记录器，可选。不传就不记录事件。

    def execute_tool(
        state: AgentState,
    ) -> dict[str, Any]:  # 这个内层函数就是最终要注册到图里的“节点”。它接收状态，返回改动的字段。
        if not state["tool_name"]:
            return {}

        attempt = state["retry_count"] + 1
        started = (
            time.perf_counter()
        )  # time.perf_counter() 是 Python 提供的高精度计时器，专门用来测“过了多久”。
        outcome = executor.execute(
            state["tool_name"], state["tool_args"]
        )  # 包括：熔断器检查；故障注入；真正调用工具；异常捕获。
        elapsed_ms = int(
            (time.perf_counter() - started) * 1000
        )  # elapsed_ms 是“这次工具调用的总耗时”，不是“工具函数本身的耗时”。

        if recorder is not None:  # 记录事件
            recorder.record(
                "tool_call",
                node_name="execute_tool",
                tool_name=state["tool_name"],
                attempt=attempt,
                latency_ms=elapsed_ms,
                error_type=outcome.error_type,
                payload={"ok": outcome.ok},
            )

        if outcome.ok:
            return {
                "tool_result": outcome.result,
                "error_type": None,
                "error_message": None,
            }
        return {
            "error_type": outcome.error_type,
            "error_message": outcome.error_message,
        }

    return execute_tool  # 表示返回的是函数对象本身，不是调用结果


def backoff_delay(attempt: int, base_delay: float, max_delay: float) -> float:
    """第 attempt 次重试前应该等多久：指数增长，但封顶。"""
    return min(
        base_delay * (2 ** (attempt - 1)), max_delay
    )  # 计算等待时间:base_delay：基础等待时间，默认 0.1 秒。2 ** (attempt - 1)：2 的 attempt - 1 次方。min(..., max_delay)：封顶，不超过 max_delay，默认 2.0 秒。


def make_handle_failure(
    max_retries: int,
    base_delay: float = 0.1,
    max_delay: float = 2.0,
):
    """处理失败：判断能不能重试；能就等一会儿再回去。"""

    def handle_failure(state: AgentState) -> dict[str, Any]:
        can_retry = (
            state["error_type"] in RETRYABLE_ERROR_TYPES
        )  # RETRYABLE_ERROR_TYPES 是之前定义的可重试错误白名单
        has_budget = state["retry_count"] < max_retries

        if not (can_retry and has_budget):
            return {"next_action": "give_up"}

        attempt = state["retry_count"] + 1
        delay = backoff_delay(attempt, base_delay, max_delay)
        if delay > 0:
            time.sleep(delay)  # 让当前线程暂停 delay 秒。

        return {"retry_count": attempt, "next_action": "retry"}

    return handle_failure


def degrade(state: AgentState) -> dict[str, Any]:
    """降级：服务不可用时，给只读工具一个「部分可用」的答案。

    两道闸门：
      1. 只有「服务坏了」才降级；业务拒绝（订单不存在）如实报错
      2. 只有只读工具才降级；写操作不能假装成功
    """
    if state["error_type"] not in DEGRADABLE_ERROR_TYPES:
        return {}
    if state["tool_name"] not in READ_ONLY_TOOLS:
        return {}

    return {
        "tool_result": {
            "degraded": True,
            "tool": state["tool_name"],
            "reason": state["error_message"],
        },
        "error_type": None,
        "error_message": None,
    }


def build_answer(state: AgentState) -> dict[str, Any]:
    """答复：把人话组织出来，并给这次运行定性。"""
    result = state["tool_result"]

    if result is not None:
        if result.get("degraded"):
            return {
                "final_answer": (f"【降级】{result['tool']} 暂时不可用：{result['reason']}"),
                "status": "degraded",
            }
        return {"final_answer": _summarize(result), "status": "succeeded"}

    return {
        "final_answer": f"任务失败（{state['error_type']}）：{state['error_message']}",
        "status": "failed",
    }


def _summarize(result: dict[str, Any]) -> str:
    if "refund_no" in result:
        return f"退款成功：单号 {result['refund_no']}，金额 {result['amount_cents']} 分"
    if "ticket_no" in result:
        return f"工单已创建：单号 {result['ticket_no']}"
    if "order_no" in result and "total_cents" in result:
        return (
            f"订单 {result['order_no']}：状态 {result['status']}，金额 {result['total_cents']} 分"
        )
    if "result" in result:
        return f"计算结果：{result['result']} 分"
    return "任务完成"
