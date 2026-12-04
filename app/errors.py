"""业务异常：区分「能不能重试」是这个项目的地基。"""


class ToolError(Exception):
    """所有工具异常的父类。捕获它就能网住全部工具错误。"""


class RetryableToolError(ToolError):
    """暂时没做成：超时、限流、临时断连。

    关键：这次调用没有产生副作用，重试是安全的。
    """


class NonRetryableToolError(ToolError):
    """做不成了：参数错误、订单不存在、数据格式非法。

    重试一百次结果也一样，必须立刻放弃。
    """


class UnknownOutcomeError(ToolError):
    """不知道做没做成：副作用可能已经发生，但响应在返回路上丢了。

    这是最危险的一类 —— 直接重试可能造成重复退款。
    只能用「同一个幂等键」重试，让服务端去重。
    """


class CircuitOpenError(ToolError):
    """熔断器拒绝调用：连续失败太多次，先别再打这个工具了。"""


RETRYABLE_ERROR_TYPES = frozenset({"RetryableToolError", "UnknownOutcomeError"})   #定义了一个常量集合，用来表示“哪些错误类型可以重试”
                                                                                   #frozenset 是 Python 内置的“不可变集合”。
#重试机制怎么设计的？
#我先把错误分成四类：明确成功的、明确失败但可重试的、明确失败且不可重试的、以及最危险的第三类——副作用可能已经发生但我不知道。
#                前两类靠异常类型就能判断，第三类必须配合幂等键才能安全重试。
#                这样重试策略不是'失败就重试'，而是'只有确认没做成的，才重试'。