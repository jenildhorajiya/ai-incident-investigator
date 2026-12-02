"""Development session and private dashboard API checks."""

import asyncio
import os
import re
import secrets
from uuid import uuid4

import pytest
from dashboard_support import RAW_LOG, RAW_SPAN, fixture_runtime
from fastapi.testclient import TestClient
from investigation_support import new_state
from test_telemetry import TRACE_ID

from incident_api.dashboard import auth, routes
from incident_api.dashboard.auth import DevSessions
from incident_api.dashboard.store import QuotaExhausted
from incident_api.main import app

PREFIX = "/api/live"


def test_live_is_disabled_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DASHBOARD_LIVE_ENABLED", raising=False)
    with TestClient(app) as client:
        assert client.get(PREFIX + "/session").status_code == 503
        assert client.get("/healthz").status_code == 200


def test_session_expires_and_rejects_forgery(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(auth, "time", lambda: 100)
    config = DevSessions({"analyst": secrets.token_urlsafe(32)}, os.urandom(32), False)
    cookie = config.issue("analyst")
    assert config.owner(cookie) == "analyst"
    assert config.owner(cookie.replace("analyst", "other")) is None
    assert config.owner(cookie[:-1] + "z") is None
    monkeypatch.setattr(auth, "time", lambda: 100 + auth.SESSION_SECONDS)
    assert config.owner(cookie) is None


@pytest.mark.investigation_postgres
@pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="Requires PostgreSQL")
def test_dashboard_permissions_quotas_and_progress(monkeypatch) -> None:
    live = fixture_runtime(os.environ["DATABASE_URL"])
    asyncio.run(live.store.migrate())
    owner, other = ("test-" + uuid4().hex for _ in range(2))
    token, other_token = (secrets.token_urlsafe(32) for _ in range(2))
    config = DevSessions({owner: token, other: other_token}, os.urandom(32), False)
    monkeypatch.setitem(app.dependency_overrides, routes.sessions, lambda: config)
    monkeypatch.setitem(app.dependency_overrides, routes.runtime, lambda: live)

    with TestClient(app) as client, TestClient(app) as second:
        body = {"question": "Check the payment service", "service": "payment-service"}
        assert client.post(PREFIX + "/runs", json=body).status_code == 401
        invalid = client.post(PREFIX + "/session", json={"owner": "*", "token": token})
        assert invalid.status_code == 422 and token not in invalid.text
        login = client.post(PREFIX + "/session", json={"owner": owner, "token": token})
        assert login.status_code == 200
        assert "HttpOnly" in login.headers["set-cookie"]
        assert "SameSite=strict" in login.headers["set-cookie"]
        assert (
            client.post(
                PREFIX + "/runs", json=body, headers={"Sec-Fetch-Site": "cross-site"}
            ).status_code
            == 403
        )
        for invalid_body in (
            {"minutes": 481},
            {"question": "   "},
            {"trace_id": TRACE_ID},
        ):
            assert (
                client.post(PREFIX + "/runs", json={**body, **invalid_body}).status_code
                == 422
            )

        created = client.post(PREFIX + "/runs", json={**body, "minutes": 480})
        assert created.status_code == 202
        path = f"{PREFIX}/runs/{created.json()['id']}"
        assert second.get(path).status_code == 401
        assert second.get(path + "/events").status_code == 401
        assert (
            second.post(
                PREFIX + "/session", json={"owner": other, "token": other_token}
            ).status_code
            == 200
        )
        assert second.get(path).status_code == 404
        assert second.get(path + "/events").status_code == 404
        response = client.get(path)
        assert "no-store" in response.headers["cache-control"]
        assert response.json()["report"]["status"] == "complete"
        assert {row["kind"] for row in response.json()["evidence"]} == {
            "metric",
            "log",
            "span",
        }
        assert "[redacted ID]" in response.text
        for restricted in (TRACE_ID, RAW_LOG, RAW_SPAN, "/api/traces/"):
            assert restricted not in response.text

        all_events = client.get(path + "/events")
        ids = re.findall(r"^id: (\d+)$", all_events.text, re.M)
        assert all_events.headers["content-type"].startswith("text/event-stream")
        assert ids == list(map(str, range(len(ids))))
        assert len(ids) > 2
        assert TRACE_ID not in all_events.text
        assert "event: terminal" in all_events.text
        resumed = client.get(path + "/events?after=0", headers={"Last-Event-ID": "2"})
        assert re.findall(r"^id: (\d+)$", resumed.text, re.M) == ids[3:]
        assert client.get(path + "/events?after=999999999").status_code == 400
        assert client.post(PREFIX + "/runs", json=body).status_code == 429
        assert client.post(PREFIX + "/logout", json={}).status_code == 204
        assert client.get(path).status_code == 401

        failure = second.post(
            PREFIX + "/runs", json={"question": "Test worker failure"}
        )
        fail_path = f"{PREFIX}/runs/{failure.json()['id']}"
        report = second.get(fail_path).json()["report"]
        assert report["reason"] == "worker_failure"
        assert "restricted worker error" not in str(report)


@pytest.mark.investigation_postgres
@pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="Requires PostgreSQL")
def test_quota_is_atomic_under_concurrent_starts() -> None:
    async def verify() -> None:
        live = fixture_runtime(os.environ["DATABASE_URL"])
        await live.store.migrate()
        owner = "test-" + uuid4().hex
        results = await asyncio.gather(
            *(
                live.store.create_owned(owner, live.quota, new_state())
                for _ in range(5)
            ),
            return_exceptions=True,
        )
        assert results.count(None) == 1
        assert sum(isinstance(result, QuotaExhausted) for result in results) == 4

    asyncio.run(verify())
