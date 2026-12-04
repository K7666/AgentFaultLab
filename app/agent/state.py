"""Agent 状态：整张图共享的「当前情况表」。"""

from typing import Any, TypedDict   #Any：表示“任意类型”。TypedDict：Python 标准库 typing 里的一个特殊类型，用来定义“有固定字段的字典”。


class AgentState(TypedDict):   #虽然写起来像类，但运行时它创建出来的对象仍然是普通 dict。
    """一次任务执行的全部上下文。

    所有节点都读它、都往里写。想增加一个字段，就加在这里 ——
    这张表就是「一次 Agent 运行的完整快照」。
    """

    run_id: str                   # 本次运行的唯一编号，贯穿日志和轨迹
    user_request: str             # 用户原话
    intent: str                   # 理解出来的意图
    tool_name: str                # 要调用哪个工具
    tool_args: dict[str, Any]     # 工具参数
    tool_result: dict[str, Any] | None   # 工具返回结果      dict[str, Any] 意思是“键是字符串，值是任意类型”。
    error_type: str | None        # 失败时的错误类型
    error_message: str | None     # 失败时的错误信息
    retry_count: int              # 已经重试了几次
    final_answer: str             # 最终给用户的答复
    status: str                   # pending / succeeded / failed    当前状态：待处理/成功/失败
    next_action: str              # handle_failure 的决定：retry / give_up

def new_state(run_id: str, user_request: str) -> AgentState:
    """造一份初始状态，把该填的默认值都填好。"""
    return AgentState(
        run_id=run_id,
        user_request=user_request,
        intent="",
        tool_name="",
        tool_args={},
        tool_result=None,
        error_type=None,
        error_message=None,
        retry_count=0,
        final_answer="",
        status="pending",
        next_action="",
    )