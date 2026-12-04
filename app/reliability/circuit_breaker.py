"""熔断器：连续失败太多次，就先别打这个工具了。

三个状态：
    closed    正常放行
    open      直接拒绝，不再调用
    half_open 只放行一次试探，成功则恢复，失败则重新打开
"""

import time   #用来获取当前时间，判断冷却是否结束。
from typing import Callable   #类型提示，表示“可调用的东西”。

from app.errors import CircuitOpenError   #熔断器打开时抛的异常。


class CircuitBreaker:
    def __init__(
        self,
        failure_threshold: int = 3,                 #连续失败几次打开熔断器。
        cooldown_seconds: float = 5.0,              #打开后冷却多少秒才放试探。
        clock: Callable[[], float] = time.monotonic,#time.monotonic：单调递增的秒数。
    ) -> None:
        self.failure_threshold = failure_threshold
        self.cooldown_seconds = cooldown_seconds
        self._clock = clock
        self.state = "closed"                       #初始状态是 closed，正常放行。
        self.failures = 0                           #累计失败次数。它只在 closed 状态下累计，record_failure 里会看。
        self.opened_at = 0.0                        #熔断器打开的时间。打开时记录，用来算冷却有没有结束。

    def before_call(self, tool_name: str) -> None:
        """调用前检查：要不要放行？"""
        if self.state == "closed":
            return                       #放行。不抛错。

        if self.state == "open":
            elapsed = self._clock() - self.opened_at
            if elapsed < self.cooldown_seconds:
                remaining = self.cooldown_seconds - elapsed   #算剩余时间，抛 CircuitOpenError，消息里带上剩余秒数
                raise CircuitOpenError(
                    f"{tool_name} 熔断中：还需约 {remaining:.1f}s 才放行试探"   #:.1f 表示保留一位小数。
                )
            self.state = "half_open"  #如果冷却时间到了：把状态改成 half_open 然后放行这次调用。
            return


    def record_success(self) -> None:  #任何一次成功调用后调用这个方法：状态恢复 closed；失败计数清零。
        self.state = "closed"
        self.failures = 0

    def record_failure(self) -> None:  #记录失败
        self.failures += 1             #失败计数加 1。
        if self.state == "half_open" or self.failures >= self.failure_threshold:   #两个条件满足任一，就打开熔断器
            self.state = "open"
            self.opened_at = self._clock()    #记录打开时间，用来算冷却。



#                 失败次数 >= 阈值
#     closed ──────────────────────→ open
#      ↑                              │
#      │                              │ 冷却时间到
#      │                              ↓
#      │       试探成功          half_open
#      └──────────────────────────────┘
#                                     │
#                                     │ 试探失败
#                                     ↓
#                                   open