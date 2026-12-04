"""把节点和边装配成一张可执行的图。"""

from langgraph.graph import END, START, StateGraph

from app.agent import nodes
from app.agent.state import AgentState
from app.reliability.executor import BaselineToolExecutor, ResilientToolExecutor
#哪些错误可以重试；"RetryableToolError"：可重试的工具错误。"UnknownOutcomeError"：结果未知的错误，比如超时，可能成功也可能失败，重试一下看看。
from app.errors import RETRYABLE_ERROR_TYPES


def _route_after_execute(state: AgentState) -> str:
    return "ok" if state["tool_result"] is not None else "failed"


def build_graph(executor, max_retries: int = 0, base_delay: float = 0.1, max_delay: float = 2.0,):
    """装配图。重试策略是这张图的属性，编译后无法被调用方覆盖。"""

    handle_failure = nodes.make_handle_failure(max_retries, base_delay, max_delay)

    def route_after_failure(state: AgentState) -> str:
        return state["next_action"]
    g = StateGraph(AgentState)    #创建一个状态图，共享状态类型是 AgentState。g 是图构建器，后面往里加节点、加边，最后 compile() 成可执行图。
    #add_node(节点名, 函数) 把函数注册成图里的一个节点。第一个参数是节点名，字符串，后面连边时用；第二个参数是节点函数，接收 state，返回改动的字段字典。
    g.add_node("understand_request", nodes.understand_request)
    g.add_node("prepare_tool_call", nodes.prepare_tool_call)
    g.add_node("execute_tool", nodes.make_execute_tool(executor)) #nodes.make_execute_tool(executor) 是调用工厂函数，返回内层 execute_tool 函数。
    g.add_node("handle_failure", handle_failure)
    g.add_node("build_answer", nodes.build_answer)
    g.add_node("degrade", nodes.degrade)

    g.add_edge(START, "understand_request")
    g.add_edge("understand_request", "prepare_tool_call")
    g.add_edge("prepare_tool_call", "execute_tool")

    g.add_conditional_edges(    #add_conditional_edges(起点节点, 路由函数, 映射表)
        "execute_tool",
        _route_after_execute,                                    #调用 _route_after_execute(state)
        {"ok": "build_answer", "failed": "handle_failure"},      #execute_tool 成功 → build_answer
    )                                                            #execute_tool 失败 → handle_failure
    g.add_conditional_edges(
        "handle_failure",                                        #调用 _route_after_failure(state)
        route_after_failure,                                    #"retry" → 回到 execute_tool。
        {"retry": "execute_tool", "give_up": "degrade"},    #"give_up" → 去 build_answer。
    )
    g.add_edge("degrade", "build_answer")
    g.add_edge("build_answer", END)

    return g.compile()    #compile() 把“构建器”变成“可执行图”。
#注意：下一个节点拿到的 state，是合并后的完整状态，不是上一个节点返回的那个字典，因为LangGraph 会先把这个字典“合并”回共享状态

def build_baseline_graph(injector=None):
    """对照组：一次调用，失败即结束。"""
    return build_graph(BaselineToolExecutor(injector), max_retries=0)


def build_resilient_graph(injector=None, max_retries: int = 3, base_delay: float = 0.1):
    """加固版：允许重试，并且每次重试前等指数级的时间。"""
    return build_graph(ResilientToolExecutor(injector), max_retries=max_retries, base_delay=base_delay,)