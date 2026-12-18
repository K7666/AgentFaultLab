"""Agent 状态：整张图共享的「当前情况表」。"""

from typing import Any, TypedDict

from app.agent.provider import SYSTEM_PROMPT


class AgentState(TypedDict):
    """一次任务执行的全部上下文。

    messages 是完整的对话（OpenAI 格式）：
    - system：行为准则
    - user：用户说的话
    - assistant：模型的决定（可能带 tool_calls）
    - tool：工具执行结果

    模型每一轮都能看到全部 messages —— 这就是「自主循环」的关键。
    """

    run_id: str
    user_id: str
    user_request: str
    messages: list[dict[str, Any]]
    step_count: int
    retry_count: int
    tool_result: dict[str, Any] | None
    error_type: str | None
    error_message: str | None
    has_tool_success: bool
    has_tool_failure: bool
    degraded: bool
    final_answer: str
    status: str


def new_state(run_id: str, user_request: str, user_id: str = "default") -> AgentState:
    """造一份初始状态：system 提示 + 用户请求，其余清零。"""
    return AgentState(
        run_id=run_id,
        user_id=user_id,
        user_request=user_request,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_request},
        ],
        step_count=0,
        retry_count=0,
        tool_result=None,
        error_type=None,
        error_message=None,
        has_tool_success=False,
        has_tool_failure=False,
        degraded=False,
        final_answer="",
        status="pending",
    )
