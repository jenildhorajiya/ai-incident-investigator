"""Credential-free live dashboard fixture with real graph, API, and PostgreSQL."""

import asyncio
import json
import os
from contextlib import asynccontextmanager
from dataclasses import replace

import httpx
from investigation_support import ScriptedModel
from test_telemetry import SPAN_ID, TRACE_ID, signals

from incident_api.dashboard import routes
from incident_api.dashboard.auth import DevSessions
from incident_api.dashboard.store import DashboardStore
from incident_api.dashboard.worker import LiveRuntime
from incident_api.investigation.graph import Investigator
from incident_api.investigation.models import (
    DraftReport,
    InvestigationState,
    Limits,
    Pricing,
)
from incident_api.investigation.store import PostgresSession
from incident_api.main import app
from incident_api.telemetry.live import LiveTelemetryProvider

RAW_LOG = "restricted raw log body"
RAW_SPAN = "restricted raw span name"


class TestReportModel(ScriptedModel):
    async def generate(self, prompt, schema, output_tokens):
        assert RAW_LOG not in prompt
        assert RAW_SPAN not in prompt
        assert SPAN_ID not in json.dumps(json.loads(prompt)["evidence"])
        reply = await super().generate(prompt, schema, output_tokens)
        if issubclass(schema, DraftReport):
            report = json.loads(reply.text)
            report["conclusion"]["statement"] += f" Internal trace {TRACE_ID}."
            return replace(reply, text=json.dumps(report))
        return reply


def fixture_transport(state: InvestigationState) -> httpx.MockTransport:
    start = state.request.window.start_ns + 2_000_000_000
    data = signals(start, TRACE_ID)
    resource = data["traces"]["batches"][0]
    resource["resource"]["attributes"][0]["value"]["stringValue"] = "payment-service"
    for span in resource["scopeSpans"][0]["spans"]:
        span["name"] = RAW_SPAN
    data["logs"][0]["stream"]["service_name"] = "payment-service"
    for row in data["logs"][0]["values"]:
        row[1] = RAW_LOG

    def handle(request: httpx.Request) -> httpx.Response:
        match request.url.path:
            case "/api/v1/query_range":
                metric = request.url.params["query"].split("{")[0]
                rows = data["metrics"][metric]
                rows[0]["metric"]["service_name"] = "payment-service"
                result = {"resultType": "matrix", "result": rows}
            case "/loki/api/v1/query_range":
                result = {"resultType": "streams", "result": data["logs"]}
            case path if path == "/api/traces/" + TRACE_ID:
                return httpx.Response(200, json=data["traces"])
            case _:
                return httpx.Response(404)
        return httpx.Response(200, json={"status": "success", "data": result})

    return httpx.MockTransport(handle)


async def fixture_runner(
    state: InvestigationState,
    session: PostgresSession,
) -> InvestigationState:
    if state.request.question == "Test worker failure":
        raise RuntimeError("restricted worker error")
    if state.request.question == "Test progress reconnect":
        await asyncio.sleep(3)
    telemetry = LiveTelemetryProvider(transport=fixture_transport(state))
    try:
        return await Investigator(
            telemetry,
            TestReportModel(),
            session,
            state.request.dataset_id,
        ).run(state)
    finally:
        await telemetry.aclose()


def fixture_runtime(dsn: str, *, quota: int = 1) -> LiveRuntime:
    return LiveRuntime(
        DashboardStore(dsn),
        fixture_runner,
        "test-model",
        Pricing(input_nanos=20, output_nanos=100),
        Limits(),
        quota,
    )


def create_app():
    credentials = os.environ["DASHBOARD_TEST_TOKEN"]
    owner = os.environ["DASHBOARD_TEST_OWNER"]
    live = fixture_runtime(os.environ["DATABASE_URL"], quota=2)
    config = DevSessions({owner: credentials}, os.urandom(32), False)
    app.dependency_overrides[routes.sessions] = lambda: config
    app.dependency_overrides[routes.runtime] = lambda: live

    @asynccontextmanager
    async def lifespan(_app):
        await live.store.migrate()
        yield

    app.router.lifespan_context = lifespan
    return app
