"""图的五个节点。每个节点只做一件事，只返回它改动的字段。"""

from typing import Any

from app.agent.provider import get_provider
from app.agent.state import AgentState
from app.reliability.executor import TOOL_REGISTRY


def understand_request(state: AgentState) -> dict[str, Any]:
    """理解：把用户请求解析成一次工具调用。"""
    try:
        call = get_provider().plan(state["user_request"])
    except ValueError as exc:    #Provider 的 plan 在请求格式不对时抛 ValueError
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


def make_execute_tool(executor):      #在此项目里，执行器有两类：BaselineToolExecutor：调一次，失败就结束；ResilientToolExecutor：带重试、熔断、降级。所以 executor 可以是其中任何一个。只要它有 execute 方法，就能传进来。
    """执行：调一次工具。用工厂是为了把执行器注入进来。"""

    def execute_tool(state: AgentState) -> dict[str, Any]:    #这个内层函数就是最终要注册到图里的“节点”。它接收状态，返回改动的字段。
        if state["error_type"] is not None:
            return {}
        outcome = executor.execute(state["tool_name"], state["tool_args"])
        if outcome.ok:
            return {"tool_result": outcome.result}
        return {
            "error_type": outcome.error_type,
            "error_message": outcome.error_message,
        }

    return execute_tool       #表示返回的是函数对象本身，不是调用结果


def handle_failure(state: AgentState) -> dict[str, Any]:
    """处理失败：只记账。要不要重试由条件边决定。"""
    return {"retry_count": state["retry_count"] + 1}


def build_answer(state: AgentState) -> dict[str, Any]:
    """答复：把人话组织出来，并给这次运行定性。"""
    if state["tool_result"] is not None:
        return {"final_answer": _summarize(state["tool_result"]), "status": "succeeded"}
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
            f"订单 {result['order_no']}：状态 {result['status']}，"
            f"金额 {result['total_cents']} 分"
        )
    if "result" in result:
        return f"计算结果：{result['result']} 分"
    return "任务完成"