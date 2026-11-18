"""业务异常：区分一个错误“能不能重试”是这个项目的地基。"""


class ToolError(Exception):   #Exception 是 Python 自带的“所有普通异常的父类”。
    """所有工具异常的父类。捕获它就能网住全部工具错误。"""


class NonRetryableToolError(ToolError):
    """做不成了：参数错误、订单不存在。重试一百次结果也一样，别试。"""