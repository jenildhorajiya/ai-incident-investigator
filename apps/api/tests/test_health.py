from fastapi.testclient import TestClient

from incident_api.main import app


def test_health_response() -> None:
    with TestClient(app) as client:
        response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_rejects_post() -> None:
    with TestClient(app) as client:
        assert client.post("/healthz").status_code == 405
