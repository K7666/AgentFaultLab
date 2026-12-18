"""HTTP 服务：健康检查 + 带记忆的流式对话接口。"""

import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agent.conversation import open_checkpointer, stream_turn
from app.agent.graph import build_resilient_graph
from app.agent.provider import get_provider
from app.db import get_connection, init_db


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    init_db()
    yield


app = FastAPI(title="AgentFaultLab", version="0.1.0", lifespan=lifespan)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1)
    user_id: str = Field(default="default", min_length=1)
    thread_id: str | None = None


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.get("/health")
def health() -> dict[str, str]:
    """返回服务与数据库状态。数据库打不开会直接 500。"""
    conn = get_connection()
    try:
        conn.execute("SELECT 1").fetchone()
    finally:
        conn.close()
    return {"status": "ok"}


@app.post("/chat")
def chat(request: ChatRequest) -> StreamingResponse:
    """流式对话：同一 user_id + thread_id 的多轮对话会记住上一轮。"""
    thread_id = request.thread_id or str(uuid.uuid4())

    def event_stream():
        try:
            with open_checkpointer() as checkpointer:
                provider = get_provider()
                graph = build_resilient_graph(
                    provider=provider,
                    checkpointer=checkpointer,
                )
                for event, data in stream_turn(
                    graph,
                    request.user_id,
                    thread_id,
                    request.message,
                    provider=provider,
                ):
                    yield _sse(event, data)
        except Exception as exc:  # noqa: BLE001 - 出错时也要让 SSE 客户端收到提示
            yield _sse("error", {"message": str(exc)})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
