"""HTTP 服务：暴露健康检查接口，供 Docker 和监控探活。"""

from fastapi import FastAPI

from app.db import get_connection

app = FastAPI(title="AgentFaultLab", version="0.1.0")


@app.get("/health")  # 装饰器，给函数注册一条路由：
def health() -> dict[str, str]:
    """返回服务与数据库状态。数据库打不开会直接 500。"""
    conn = get_connection()
    try:
        conn.execute(
            "SELECT 1"
        ).fetchone()  # 真正打开一次 SQLite 连接并执行简单查询。这是最简单的查询：不查任何表，只返回常量 1。
    finally:
        conn.close()
    return {"status": "ok"}
