"""故障注入：可配置、可复现、有边界的故障制造。"""

from typing import Any, Literal   #Any：任意类型，用于 result: Any；Literal：限定取值只能是列出的几个字符串之一。

from pydantic import BaseModel, ConfigDict, Field   #BaseModel：Pydantic 模型基类；ConfigDict：Pydantic 的配置字典，用来设置模型行为，比如冻结；Field：给字段加约束，比如 ge=1。

from app.errors import (
    NonRetryableToolError,
    RetryableToolError,
    UnknownOutcomeError,
)

FaultType = Literal[   #五种故障类型；Literal 表示“值只能是括号里列出的字符串之一”。
    "timeout",         #超时
    "rate_limit",      #限流
    "invalid_schema",  #返回数据格式不对
    "disconnect",      #连接中断
    "response_lost_after_side_effect", #副作用已完成但响应丢失
]


class FaultSpec(BaseModel):   #这是一个 Pydantic 模型，描述“一条故障规则”。
    """一条故障规则：对哪个工具、在第几次调用、注入哪种故障。"""

    model_config = ConfigDict(frozen=True)   #model_config 是 Pydantic 模型的配置项。
                                             #ConfigDict(frozen=True) 表示：这个模型创建后不可变。不能修改字段，不能新增字段。
    tool: str                                #对哪个工具注入故障
    type: FaultType                          #注入哪种故障。只能是 FaultType 列出的五个之一。
    trigger_on_call: int = Field(default=1, ge=1) #第几次调用触发故障。default=1：默认第 1 次调用就触发；ge=1：greater than or equal，必须大于等于 1。
    times: int = Field(default=1, ge=1)      #连续触发几次。default=1：默认只触发 1 次；ge=1：必须大于等于 1。

#例：FaultSpec(tool="create_refund", type="timeout", trigger_on_call=2, times=1)表示：对 create_refund 工具，在第 2 次调用时，注入一次超时故障。

class FaultInjector:   #故障注入器
    """按 FaultSpec 在工具调用前后制造故障。

    计数器存在实例里：一次任务执行要新建一个实例，
    否则计数会跨任务累积，故障就复现不出来了。
    """

    def __init__(self, spec: FaultSpec | None = None) -> None:
        self.spec = spec   #保存故障规则。None 表示不注入任何故障
        self._calls = 0    #每次 FaultInjector() 创建新实例，_calls 从 0 开始。同样的配置，每次任务行为一致，可复现。
        self._armed = False#标记“这次调用是否已经触发了故障”。（_armed 用来记录“这次调用是不是被选中要注入故障”，让 before_call 和 after_call 知道该不该行动。）

    def _should_fire(self, tool_name: str) -> bool:    #这次调用该不该触发故障
        """这次调用该不该触发故障？顺便把调用计数 +1。"""
        if self.spec is None or tool_name != self.spec.tool:   #两种情况不触发：self.spec is None：没配置故障规则；tool_name != self.spec.tool：当前工具不是规则里指定的工具。
            return False
        self._calls += 1   #只有工具名匹配，才把调用次数加 1。
        start = self.spec.trigger_on_call    #start：从第几次开始触发。
        end = start + self.spec.times - 1    #end：到第几次结束触发。
        return start <= self._calls <= end   #如果 _calls 在 [start, end] 区间内，返回 True，表示这次调用要触发故障。

    def before_call(self, tool_name: str) -> None:
        """工具执行前：可能直接抛错，让这次调用根本没发生。"""
        self._armed = self._should_fire(tool_name)     #调用 _should_fire，结果存到 self._armed。
        if not self._armed:                            #不注入故障，正常往下走，工具会被正常调用。
            return

        kind = self.spec.type                                 #故障类型。
        tag = f"[注入故障] {tool_name} 第 {self._calls} 次调用"  #错误信息前缀，比如 "[注入故障] create_refund 第 2 次调用"。
        #按故障类型抛不同异常
        if kind == "timeout":
            raise RetryableToolError(f"{tag}：超时")
        if kind == "rate_limit":
            raise RetryableToolError(f"{tag}：触发限流 429")
        if kind == "disconnect":
            raise RetryableToolError(f"{tag}：连接中断")
        if kind == "invalid_schema":
            raise NonRetryableToolError(f"{tag}：返回数据缺少必需字段")

    def after_call(self, tool_name: str, result: Any) -> Any:
        """工具执行后：副作用已经发生，但可以让调用方「收不到结果」。"""
        if not self._armed:   #_armed 是 before_call 设置的。如果 before_call 判断这次不触发，_armed=False，after_call 直接返回工具结果，不做任何事。
            return result
        if self.spec.type == "response_lost_after_side_effect":  #这种错误最危险，因为重试可能导致重复操作。所以它需要幂等键来兜底。
            raise UnknownOutcomeError(
                f"[注入故障] {tool_name} 第 {self._calls} 次调用："
                "副作用已完成，但响应在返回路上丢失"
            )
        return result    #以理论上走不到最后的 return result。(作为兜底)