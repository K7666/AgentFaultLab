"""HTTP 接口测试。"""

from fastapi.testclient import TestClient

from app.api import app


def test_health_ok(fresh_db):
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
