"""HTTP 接口测试。"""

from fastapi.testclient import TestClient

from app.api import app


def test_health_ok(fresh_db):
    with TestClient(app) as client:
        response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_chat_streams_events(fresh_db):
    with TestClient(app) as client:
        with client.stream(
            "POST",
            "/chat",
            json={"message": "get_order order-001", "thread_id": "api-t1"},
        ) as response:
            status_code = response.status_code
            body = "".join(response.iter_text())

    assert status_code == 200
    assert "event: tool_calls" in body
    assert "event: tool_result" in body
    assert "event: answer" in body
    assert "event: done" in body
    assert "order-001" in body
