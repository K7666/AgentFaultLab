"""把节点和边装配成一张可执行的图。

真正的 Agent 循环：
    call_model ──(模型要求调工具)──▶ execute_tools ──▶ call_model ──▶ …
    call_model ──(模型直接回答)────▶ END
"""

import time

from langgraph.graph import END, START, StateGraph

from app.agent import nodes
from app.agent.provider import get_provider
from app.agent.state import AgentState
from app.reliability.executor import (
    BaselineToolExecutor,
    NaiveRetryToolExecutor,
    ResilientToolExecutor,
)


def build_graph(
    executor,
    max_retries: int = 0,
    base_delay: float = 0.1,
    max_delay: float = 2.0,
    recorder=None,
    allow_degrade: bool = False,
    max_steps: int = 6,
    provider=None,
    checkpointer=None,
):
    """装配 Agent 循环。

    max_retries：工具失败后最多重试几次；
    allow_degrade：只读工具重试耗尽后，是否给一个降级结果；
    max_steps：最多让模型决策几轮，防止模型反复调工具停不下来；
    checkpointer：传入后编译成带记忆的图（单轮/跨轮状态都会持久化）。
    """
    active_provider = provider if provider is not None else get_provider()
    call_model = nodes.make_call_model(active_provider, max_steps=max_steps)
    execute_tools = nodes.make_execute_tools(
        executor,
        recorder=recorder,
        max_retries=max_retries,
        base_delay=base_delay,
        max_delay=max_delay,
        allow_degrade=allow_degrade,
    )

    def instrument(name: str, fn):
        """给节点套一层计时与记录。没有 recorder 就原样返回。"""
        if recorder is None:
            return fn

        def wrapped(state: AgentState):
            started = time.perf_counter()
            patch = fn(state)
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            recorder.record("node", node_name=name, latency_ms=elapsed_ms)
            return patch

        return wrapped

    def route_after_model(state: AgentState) -> str:
        """模型这一轮有没有要求调用工具？"""
        return "tools" if state["messages"][-1].get("tool_calls") else "end"

    g = StateGraph(AgentState)
    g.add_node("call_model", instrument("call_model", call_model))
    g.add_node("execute_tools", instrument("execute_tools", execute_tools))

    g.add_edge(START, "call_model")
    g.add_conditional_edges(
        "call_model",
        route_after_model,
        {"tools": "execute_tools", "end": END},
    )
    g.add_edge("execute_tools", "call_model")
    return g.compile(checkpointer=checkpointer)


def build_baseline_graph(injector=None, recorder=None, provider=None, checkpointer=None):
    """对照组：不重试、不熔断、不降级。"""
    return build_graph(
        BaselineToolExecutor(injector),
        max_retries=0,
        recorder=recorder,
        allow_degrade=False,
        provider=provider,
        checkpointer=checkpointer,
    )


def build_resilient_graph(
    injector=None,
    max_retries: int = 3,
    base_delay: float = 0.1,
    recorder=None,
    provider=None,
    checkpointer=None,
):
    """加固版：重试 + 熔断 + 只读降级。"""
    return build_graph(
        ResilientToolExecutor(injector),
        max_retries=max_retries,
        base_delay=base_delay,
        recorder=recorder,
        allow_degrade=True,
        provider=provider,
        checkpointer=checkpointer,
    )


def build_naive_graph(
    injector=None,
    max_retries: int = 3,
    base_delay: float = 0.1,
    recorder=None,
    provider=None,
    checkpointer=None,
):
    """朴素重试版：重试但不保幂等键，用来暴露重复副作用。"""
    return build_graph(
        NaiveRetryToolExecutor(injector),
        max_retries=max_retries,
        base_delay=base_delay,
        recorder=recorder,
        allow_degrade=True,
        provider=provider,
        checkpointer=checkpointer,
    )
