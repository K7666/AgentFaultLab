"""MCP 客户端：用代码去调用 MCP 服务端暴露的工具。"""

import os  # 用来读环境变量 os.environ
import sys  # 用来拿当前 Python 解释器的路径 sys.executable。
from collections.abc import AsyncIterator  # 类型提示用，表示"异步迭代器"。
from contextlib import asynccontextmanager  # 把异步生成器变成异步上下文管理器。
from pathlib import Path  # 路径类型。

from mcp import (  # Client：MCP 客户端类，用来连接服务端、调用工具。StdioServerParameters：描述“怎么启动服务端子进程”的参数对象。
    Client,
    StdioServerParameters,
)


def server_params(
    db_path: str | Path | None = None,
) -> StdioServerParameters:  # db_path：数据库路径，可选。
    """描述「如何启动我们的 MCP 服务端」。"""  # str | Path | None：可以是字符串、Path 对象，或者不传（None）。= None：默认不传。
    env = None  # 默认 env = None：不传额外环境变量，子进程继承父进程环境。
    if db_path is not None:  # 如果传了 db_path
        env = {
            **os.environ,
            "AGENTFAULT_DB": str(db_path),
        }  # 意思是：把旧字典的所有键值复制过来，再加上/覆盖一个新键。结果是一个新字典，包含原环境变量，外加 AGENTFAULT_DB。
    return StdioServerParameters(  # StdioServerParameters 描述“怎么启动服务端子进程”
        command=sys.executable,  # command=sys.executable：用当前这个 Python 解释器去启动。
        args=[
            "-m",
            "app.mcp_server",
        ],  # args=["-m", "app.mcp_server"]：相当于命令行执行：python -m app.mcp_server
        env=env,  # env=env：子进程的环境变量。
    )


@asynccontextmanager  # @asynccontextmanager 是 contextlib 提供的装饰器。它把一个“异步生成器函数”变成“可以配合 async with 使用的上下文管理器”。
async def connect(
    db_path: str | Path | None = None,
) -> AsyncIterator[
    Client
]:  # 异步函数调用时不会立刻执行完，而是返回一个协程对象，需要 await 或异步上下文管理器来驱动。
    """打开一条到 MCP 服务端的连接，退出时自动关闭（并终止子进程）。"""
    async with Client(
        server_params(db_path)
    ) as client:  # 启动服务端子进程、建立连接，拿到 client。
        yield client  # 把 client 交给调用方使用。


# yield 在这里的意思是：“先执行到这里，把 client 交给外面用；外面用完了，再回来继续执行后面的清理。”
