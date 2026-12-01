"""Hosted authentication, revocation, admission limits, and restart recovery."""

import asyncio
import os
import secrets
import ssl
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from dashboard_support import fixture_runtime
from fastapi.testclient import TestClient
from investigation_support import new_state
from psycopg.conninfo import conninfo_to_dict

from incident_api import main
from incident_api.dashboard import routes
from incident_api.dashboard.hosted import AUTH_COOKIE, FLOW_COOKIE, HostedSessions
from incident_api.dashboard.store import (
    DashboardStore,
    HostedDatabaseConfigError,
    QuotaExhausted,
    hosted_dsn,
)
from incident_api.investigation.models import Limits
from incident_api.main import app

HOST = "https://investigator.example"
LIVE = "/api/live"


def test_hosted_disabled_blocks_direct_live_access(monkeypatch) -> None:
    monkeypatch.setenv("DASHBOARD_HOSTED", "1")
    monkeypatch.setenv("DASHBOARD_LIVE_ENABLED", "0")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with TestClient(app, base_url=HOST) as client:
        assert client.get("/readyz").json()["database"] == "not_configured"
        assert client.get(LIVE + "/session").status_code == 404
        assert client.post(LIVE + "/runs", content="{invalid").status_code == 404


def test_hosted_readiness_reports_database_without_live(monkeypatch) -> None:
    calls = []

    async def verify(dsn: str) -> None:
        calls.append(dsn)

    monkeypatch.setattr(main, "verify_database", verify)
    monkeypatch.setenv("DASHBOARD_HOSTED", "1")
    monkeypatch.setenv("DASHBOARD_LIVE_ENABLED", "0")
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql://db.example/test?sslmode=verify-full"
    )
    with TestClient(app, base_url=HOST) as client:
        assert client.get("/readyz").json() == {"status": "ok", "database": "ready"}
        assert client.get(LIVE + "/session").status_code == 404
    assert calls == ["postgresql://db.example/test?sslmode=verify-full"]


def test_hosted_readiness_reports_pooler_without_disabling_replay(
    monkeypatch, caplog
) -> None:
    monkeypatch.setenv("DASHBOARD_HOSTED", "1")
    monkeypatch.setenv("DASHBOARD_LIVE_ENABLED", "0")
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql://db-pooler.example/test?sslmode=require"
    )
    with TestClient(app, base_url=HOST) as client:
        assert client.get("/readyz").json()["database"] == "unavailable"
        assert client.get("/healthz").status_code == 200
    assert "expected a direct database host" in caplog.text
    assert "db-pooler.example" not in caplog.text


@pytest.mark.parametrize("prefix,suffix", [("", ""), ("psql '", "'")])
def test_hosted_dsn_requires_verified_tls(prefix: str, suffix: str) -> None:
    dsn = hosted_dsn(
        prefix
        + "postgresql://db.example/test?sslmode=require&channel_binding=require"
        + suffix
    )
    settings = conninfo_to_dict(dsn)
    assert settings["sslmode"] == "verify-full"
    assert settings["sslrootcert"] == (
        ssl.get_default_verify_paths().cafile or "system"
    )
    assert settings["channel_binding"] == "require"
    with pytest.raises(HostedDatabaseConfigError):
        hosted_dsn("psql 'postgresql://db.example/test' -c 'SELECT 1'")


def test_misconfigured_hosted_mode_reports_not_ready(monkeypatch) -> None:
    monkeypatch.setenv("DASHBOARD_HOSTED", "1")
    monkeypatch.setenv("DASHBOARD_LIVE_ENABLED", "1")
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    with TestClient(app, base_url=HOST) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/readyz").status_code == 503


@pytest.mark.investigation_postgres
@pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="Requires PostgreSQL")
def test_oauth_session_revocation_and_owner_scoping(monkeypatch) -> None:
    dsn = os.environ["DATABASE_URL"]
    live = fixture_runtime(dsn)
    asyncio.run(live.store.migrate())
    proxy_key = secrets.token_urlsafe(32)
    provider_secret = secrets.token_urlsafe(32)
    provider_token = secrets.token_hex(32)
    first_id = secrets.randbelow(2**61) + 1
    alt_id = first_id + 1
    identities = iter(
        [(first_id + 2, "other"), (first_id, "first"), (alt_id, "second")]
    )
    exchanges: list[httpx.Request] = []

    def provider(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/login/oauth/access_token":
            exchanges.append(request)
            form = parse_qs(request.read().decode())
            assert form["client_secret"] == [provider_secret]
            assert len(form["code_verifier"][0]) == 43
            return httpx.Response(200, json={"access_token": provider_token})
        assert request.url == "https://api.github.com/user"
        assert request.headers["authorization"] == f"Bearer {provider_token}"
        uid, login = next(identities)
        return httpx.Response(200, json={"id": uid, "login": login})

    config = HostedSessions(
        HOST,
        "client",
        provider_secret,
        frozenset({first_id, alt_id}),
        live.store,
        httpx.MockTransport(provider),
    )
    monkeypatch.setenv("DASHBOARD_HOSTED", "1")
    monkeypatch.setenv("DASHBOARD_LIVE_ENABLED", "0")
    monkeypatch.setenv("DASHBOARD_PROXY_SECRET", proxy_key)
    monkeypatch.delenv("DATABASE_URL")
    monkeypatch.setattr(HostedSessions, "from_env", classmethod(lambda _: config))
    forwarded = {"x-incident-proxy-secret": proxy_key}

    with (
        TestClient(app, base_url=HOST, headers=forwarded) as first,
        TestClient(app, base_url=HOST, headers=forwarded) as second,
    ):
        assert first.get(LIVE + "/session").status_code == 401
        assert (
            first.post(
                LIVE + "/session",
                json={
                    "owner": "analyst",
                    "token": secrets.token_urlsafe(32),
                },
            ).status_code
            == 404
        )

        def authorize(client: TestClient) -> str:
            start = client.get(LIVE + "/oauth/start", follow_redirects=False)
            assert start.status_code == 303
            assert "Secure" in start.headers["set-cookie"]
            assert start.headers["set-cookie"].startswith(FLOW_COOKIE + "=")
            link = urlsplit(start.headers["location"])
            query = parse_qs(link.query)
            assert link.netloc == "github.com"
            assert query["code_challenge_method"] == ["S256"]
            assert "scope" not in query
            return query["state"][0]

        def callback(client: TestClient, state: str) -> httpx.Response:
            return client.get(
                LIVE + "/oauth/callback",
                params={"code": "temporary", "state": state},
                headers={"sec-fetch-site": "cross-site"},
                follow_redirects=False,
            )

        state = authorize(first)
        assert (
            callback(first, secrets.token_urlsafe(32))
            .headers["location"]
            .endswith("?auth_error=invalid_state")
        )
        assert not exchanges
        assert (
            callback(first, state)
            .headers["location"]
            .endswith("?auth_error=invalid_state")
        )
        assert (
            callback(first, authorize(first))
            .headers["location"]
            .endswith("?auth_error=access_denied")
        )
        signed = callback(first, authorize(first))
        assert signed.headers["location"] == HOST + "/investigate"
        assert any(
            item.startswith(AUTH_COOKIE + "=")
            and all(
                flag in item
                for flag in ("HttpOnly", "Secure", "Path=/", "SameSite=lax")
            )
            for item in signed.headers.get_list("set-cookie")
        )
        assert provider_token not in str(signed.headers)
        assert first.get(LIVE + "/session").json() == {
            "owner": "first",
            "can_start": False,
        }
        blocked = first.post(LIVE + "/runs", json={"question": "Check payment"})
        assert blocked.status_code == 503
        assert blocked.json()["detail"] == "Live investigations are disabled."
        monkeypatch.setenv("DASHBOARD_LIVE_ENABLED", "1")
        monkeypatch.setitem(app.dependency_overrides, routes.runtime, lambda: live)
        assert callback(second, authorize(second)).status_code == 303

        run = first.post(LIVE + "/runs", json={"question": "Check payment"})
        assert run.status_code == 202
        path = LIVE + "/runs/" + run.json()["id"]
        assert first.get(path).json()["report"]["status"] == "complete"
        assert second.get(path).status_code == 404
        assert second.get(path + "/events").status_code == 404
        capped = replace(live, daily_cost_nanos=1, active_limit=20)
        monkeypatch.setitem(app.dependency_overrides, routes.runtime, lambda: capped)
        before = datetime.now(UTC)
        denied = second.post(LIVE + "/runs", json={"question": "Check budget"})
        assert denied.status_code == 429
        assert denied.json()["detail"] == "Daily project model budget reached."
        reset_at = datetime.fromisoformat(denied.json()["reset_at"]).astimezone(UTC)
        assert reset_at.time() == time(0)
        assert before < reset_at <= datetime.now(UTC) + timedelta(days=1)

        stored_cookie = first.cookies.get(AUTH_COOKIE)
        assert first.post(LIVE + "/logout", json={}).status_code == 204
        assert (
            first.get(
                path, headers={"cookie": f"{AUTH_COOKIE}={stored_cookie}"}
            ).status_code
            == 401
        )


@pytest.mark.investigation_postgres
@pytest.mark.skipif(not os.getenv("DATABASE_URL"), reason="Requires PostgreSQL")
def test_hosted_budget_and_recovery_after_reopen() -> None:
    dsn = os.environ["DATABASE_URL"]

    async def verify() -> None:
        live = fixture_runtime(dsn)
        await live.store.migrate()
        prefix = f"hosted-test-{uuid4().hex}"
        states = [new_state(Limits(cost_nanos=1_000_000)) for _ in range(4)]
        async with await live.store._connect() as connection:
            cursor = await connection.execute(
                """SELECT reserved_nanos FROM dashboard_daily_cost
                   WHERE day = (now() AT TIME ZONE 'UTC')::date"""
            )
            current = await cursor.fetchone()
            cap = (current[0] if current else 0) + 2_000_000
        results = await asyncio.gather(
            *(
                live.store.create_owned(
                    f"{prefix}-{index}",
                    1,
                    state,
                    daily_cost_nanos=cap,
                    active_limit=20,
                )
                for index, state in enumerate(states)
            ),
            return_exceptions=True,
        )
        assert results.count(None) == 2
        assert all(
            isinstance(error, QuotaExhausted) and "model budget" in str(error)
            for error in results
            if error is not None
        )

        restarted = replace(live, store=DashboardStore(dsn), active_limit=20)
        queued = await restarted.store.recoverable(20)
        assert {
            state.id
            for state, result in zip(states, results, strict=True)
            if result is None
        }.issubset(queued)
        await restarted.recover()
        for index, (state, result) in enumerate(zip(states, results, strict=True)):
            if result is None:
                updated, events = await restarted.store.read_owned(
                    f"{prefix}-{index}",
                    state.id,
                    -1,
                )
                assert updated.report is not None
                assert [seq for seq, _ in events] == list(range(updated.revision + 1))
                assert events[-1][1].kind == "finished"

    asyncio.run(verify())


def test_hosted_readiness_checks_telemetry_without_enabling_live(monkeypatch) -> None:
    async def verify() -> str:
        return "ready"

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("DASHBOARD_HOSTED", "1")
    monkeypatch.setenv("DASHBOARD_LIVE_ENABLED", "0")
    monkeypatch.setenv("DASHBOARD_PROMETHEUS_URL", "https://metrics.example")
    monkeypatch.setattr(main, "verify_telemetry", verify)
    with TestClient(app, base_url=HOST) as client:
        assert client.get("/readyz").json() == {
            "status": "ok",
            "database": "not_configured",
            "telemetry": "ready",
        }
        assert client.get(LIVE + "/session").status_code == 404
