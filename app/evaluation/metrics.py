"""六项评测指标：全部从真实结果计算，不猜、不估、不伪造。"""

from dataclasses import dataclass
from math import ceil


@dataclass
class TaskResult:
    """一次任务运行的最终结果。指标就是对一串这样的结果做聚合。"""

    scenario_id: str                  # 哪个场景，比如 refund_response_lost
    version: str                      # baseline / resilient
    status: str                       # succeeded / degraded / failed
    expected_status: str              # 场景规定的理想状态
    expected_refund_count: int | None # 场景规定退款表应该增加几行，None 表示不检查
    refund_delta: int                 # 本次任务让 refunds 表增加了几行
    retry_count: int                  # 实际重试了几次
    duration_ms: int                  # 总耗时毫秒
    tool_calls_total: int             # 工具调用总次数
    tool_calls_ok: int                # 成功的工具调用次数
    has_write: bool                   # 这次任务有没有调用写工具
    fault_injected: bool              # 这个场景有没有注入故障
    ticket_delta: int = 0
    expected_ticket_count: int | None = None
    run_id: str = ""

    @property   # 这是 TaskResult 的属性，不是普通字段。用 @property 装饰，访问时像字段一样：
    def side_effects_ok(self) -> bool:
        """副作用次数是否符合预期（退款和工单分别校验）。"""
        if (
            self.expected_refund_count is not None
            and self.refund_delta != self.expected_refund_count
        ):
            return False
        if (
            self.expected_ticket_count is not None
            and self.ticket_delta != self.expected_ticket_count
        ):
            return False
        return True

    @property
    def duplicated(self) -> bool:
        """是否多写了（副作用次数超过预期）。"""
        if (
            self.expected_refund_count is not None
            and self.refund_delta > self.expected_refund_count
        ):
            return True
        if (
            self.expected_ticket_count is not None
            and self.ticket_delta > self.expected_ticket_count
        ):
            return True
        return False

    @property
    def reached_expected(self) -> bool:
        return self.status == self.expected_status and self.side_effects_ok


def _ratio(numerator: int, denominator: int) -> float:      # 安全除法
    return numerator / denominator if denominator else 0.0


def task_success_rate(results: list[TaskResult]) -> float:
    """任务成功率 = 达到正确最终状态的任务 / 全部任务。"""
    return _ratio(sum(r.reached_expected for r in results), len(results))


def fault_recovery_rate(results: list[TaskResult]) -> float:
    """故障恢复率 = 注入故障且本应成功的场景中，仍达标的比例。

    只统计 expected_status == "succeeded" 的场景：
    「设计上就该失败」的场景（金额超限、订单不存在）没有「恢复」可言，
    把它们放进分母会虚高恢复率。
    """
    candidates = [
        r
        for r in results
        if r.fault_injected and r.expected_status == "succeeded"
    ]
    return _ratio(sum(r.reached_expected for r in candidates), len(candidates))


def tool_call_success_rate(results: list[TaskResult]) -> float:
    """工具调用成功率 = 成功的工具调用次数 / 工具调用总次数。"""
    total = sum(r.tool_calls_total for r in results)
    ok = sum(r.tool_calls_ok for r in results)
    return _ratio(ok, total)


def duplicate_side_effect_rate(results: list[TaskResult]) -> float:
    """重复副作用率 = 多写了任务 / 有写操作的任务。"""
    writes = [r for r in results if r.has_write]
    return _ratio(sum(r.duplicated for r in writes), len(writes))


def average_tool_calls(results: list[TaskResult]) -> float:  #这个指标反映“效率”。重试越多，平均调用次数越高。
    """平均每个任务调了几次工具。"""
    if not results:
        return 0.0
    return sum(r.tool_calls_total for r in results) / len(results)


def percentile(values: list[int], p: float) -> int:   # P = 0.95：“95% 的请求耗时不超过这个值”。
    """最近秩法求百分位：排序后取第 ceil(p*n) 个（从 1 数）。"""
    if not values:
        return 0
    ordered = sorted(values)   # 升序排序
    rank = max(1, ceil(p * len(ordered)))
    return ordered[rank - 1]


def summarize(results: list[TaskResult]) -> dict[str, object]:
    """把一串结果压成一份指标快照。

    键一律用 ASCII —— 它们是程序之间传递的标识，不能受编码影响。
    中文标签见 METRIC_LABELS，只在展示时用。
    """
    return {
        "task_count": len(results),
        "success_count": sum(r.reached_expected for r in results),
        "task_success_rate": task_success_rate(results),
        "fault_recovery_rate": fault_recovery_rate(results),
        "tool_call_success_rate": tool_call_success_rate(results),
        "duplicate_side_effect_rate": duplicate_side_effect_rate(results),
        "p95_latency_ms": percentile([r.duration_ms for r in results], 0.95),
        "avg_tool_calls": average_tool_calls(results),
        "avg_retries": (
            sum(r.retry_count for r in results) / len(results) if results else 0.0
        ),
    }

METRIC_LABELS = {
    "task_count": "任务数",
    "success_count": "成功数",
    "task_success_rate": "任务成功率",
    "fault_recovery_rate": "故障恢复率",
    "tool_call_success_rate": "工具调用成功率",
    "duplicate_side_effect_rate": "重复副作用率",
    "p95_latency_ms": "P95 时延(ms)",
    "avg_tool_calls": "平均工具调用次数",
    "avg_retries": "平均重试次数",
}