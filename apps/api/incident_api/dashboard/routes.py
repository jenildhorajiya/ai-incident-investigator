"""Authenticated live controls and bounded, resumable SSE delivery."""

import hmac
import os
from asyncio import sleep
from collections.abc import AsyncIterator, Awaitable, Callable
from time import monotonic, time_ns
from typing import Annotated
from uuid import UUID, uuid4

import psycopg
from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Request,
    Response,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse
from fastapi.routing import APIRoute
from pydantic import Field, StringConstraints

from incident_api.investigation.models import (
    InvestigationRequest,
    InvestigationState,
    ProgressEvent,
)
from incident_api.telemetry.models import (
    MAX_WINDOW_MINUTES,
    SECOND_NS,
    Record,
    Service,
    TimeWindow,
)

from .auth import COOKIE, SESSION_SECONDS, DevSessions
from .hosted import FLOW_COOKIE, HostedSessions, OAuthError, hosted_mode, live_enabled
from .store import QuotaExhausted
from .views import RunView, event_view, run_view
from .worker import LiveRuntime


class PrivateRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()

        async def validate(request: Request) -> Response:
            private_request(request)
            try:
                return await handler(request)
            except RequestValidationError:
                return JSONResponse({"detail": "Invalid request."}, status_code=422)

        return validate


def sessions() -> DevSessions | None:
    if hosted_mode():
        return None
    result = DevSessions.from_env()
    if result is None:
        raise HTTPException(503, "Private live mode is disabled.")
    return result


def runtime() -> LiveRuntime:
    if hosted_mode() and not live_enabled():
        raise HTTPException(503, "Live investigations are disabled.")
    result = LiveRuntime.from_env()
    if result is None:
        raise HTTPException(503, "Live investigation settings are incomplete.")
    return result


SessionConfig = Annotated[DevSessions | None, Depends(sessions)]


def hosted_sessions() -> HostedSessions:
    result = HostedSessions.from_env()
    if result is None:
        raise HTTPException(503, "Hosted sign-in is not configured.")
    return result


async def identity(
    request: Request,
    dev: DevSessions | None,
) -> tuple[str, str] | None:
    if hosted_mode():
        try:
            return await hosted_sessions().identity(request)
        except psycopg.Error as error:
            raise HTTPException(503, "Session storage is unavailable.") from error
    owner = dev.owner(request.cookies.get(COOKIE, "")) if dev else None
    return (owner, owner) if owner is not None else None


async def signed_in(
    request: Request,
    dev: SessionConfig,
) -> tuple[str, str]:
    result = await identity(request, dev)
    if result is None:
        raise HTTPException(401, "Sign in to use live investigations.")
    return result


def private_request(request: Request) -> None:
    if hosted_mode():
        expected = os.getenv("DASHBOARD_PROXY_SECRET", "")
        received = request.headers.get("x-incident-proxy-secret", "")
        if len(expected) < 32 or not hmac.compare_digest(
            expected.encode(),
            received.encode(),
        ):
            raise HTTPException(404, "Not found.")
    if request.headers.get(
        "sec-fetch-site"
    ) == "cross-site" and not request.url.path.endswith("/oauth/callback"):
        raise HTTPException(403, "Cross-site requests are blocked.")
    content_type = request.headers.get("content-type", "").split(";")[0].lower()
    if request.method == "POST" and content_type != "application/json":
        raise HTTPException(415, "Use application/json.")


router = APIRouter(
    prefix="/api/live",
    route_class=PrivateRoute,
)
Owner = Annotated[tuple[str, str], Depends(signed_in)]
HostedConfig = Annotated[HostedSessions, Depends(hosted_sessions)]
Runtime = Annotated[LiveRuntime, Depends(runtime)]


class Login(Record):
    owner: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")]
    token: Annotated[str, Field(min_length=1, max_length=256)]


class StartRun(Record):
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ]
    service: Service | None = None
    minutes: Annotated[int, Field(strict=True, ge=1, le=MAX_WINDOW_MINUTES)] = 5


@router.post("/session")
async def login(
    body: Login, response: Response, config: SessionConfig
) -> dict[str, str]:
    if config is None:
        raise HTTPException(404, "Not found.")
    if not config.authenticate(body.owner, body.token):
        raise HTTPException(401, "Invalid development credentials.")
    response.set_cookie(
        COOKIE,
        config.issue(body.owner),
        max_age=SESSION_SECONDS,
        httponly=True,
        secure=config.secure,
        samesite="strict",
        path="/api/live",
    )
    return {"owner": body.owner}


@router.get("/session")
async def session(owner: Owner) -> dict[str, str | bool]:
    return {"owner": owner[1], "can_start": not hosted_mode() or live_enabled()}


@router.get("/oauth/start")
async def oauth_start(config: HostedConfig) -> Response:
    url, flow = config.authorize()
    response = RedirectResponse(url, status_code=303)
    response.set_cookie(
        FLOW_COOKIE,
        flow,
        max_age=300,
        path="/",
        httponly=True,
        secure=True,
        samesite="lax",
    )
    return response


@router.get("/oauth/callback")
async def oauth_callback(
    request: Request,
    config: HostedConfig,
    code: str = "",
    state: str = "",
) -> Response:
    response = RedirectResponse(config.origin + "/investigate", status_code=303)
    try:
        profile = await config.exchange(
            code, state, request.cookies.get(FLOW_COOKIE, "")
        )
        await config.issue(request, response, profile)
    except OAuthError as error:
        response.headers["location"] += "?auth_error=" + str(error)
    except psycopg.Error:
        response.headers["location"] += "?auth_error=session_unavailable"
    response.delete_cookie(
        FLOW_COOKIE,
        path="/",
        httponly=True,
        secure=True,
        samesite="lax",
    )
    return response


@router.post("/logout", status_code=204)
async def logout(request: Request, config: SessionConfig) -> Response:
    response = Response(status_code=204)
    if hosted_mode():
        try:
            await hosted_sessions().revoke(request, response)
        except psycopg.Error as error:
            raise HTTPException(503, "Session storage is unavailable.") from error
    elif config:
        response.delete_cookie(
            COOKIE,
            httponly=True,
            secure=config.secure,
            samesite="strict",
            path="/api/live",
        )
    return response


@router.post("/runs", status_code=202, response_model=dict[str, UUID])
async def start(
    body: StartRun,
    owner: Owner,
    live: Runtime,
    tasks: BackgroundTasks,
) -> dict[str, UUID] | Response:
    now = time_ns()
    run_id = uuid4()
    state = InvestigationState(
        id=run_id,
        request=InvestigationRequest(
            question=body.question,
            dataset_id=run_id.hex,
            mode="live",
            services=(body.service,) if body.service else tuple(Service),
            window=TimeWindow(start_ns=now - body.minutes * 60 * SECOND_NS, end_ns=now),
        ),
        model=live.model,
        pricing=live.pricing,
        limits=live.limits,
        deadline_ns=now + live.limits.seconds * SECOND_NS,
        survey_step=0,
    )
    try:
        await live.store.create_owned(
            owner[0],
            live.quota,
            state,
            daily_cost_nanos=live.daily_cost_nanos,
            active_limit=live.active_limit,
        )
    except QuotaExhausted as error:
        if error.reset_at is not None:
            return JSONResponse(
                {"detail": str(error), "reset_at": error.reset_at.isoformat()},
                status_code=429,
            )
        raise HTTPException(429, str(error)) from error
    except psycopg.Error as error:
        raise HTTPException(503, "Investigation storage is unavailable.") from error
    tasks.add_task(live.execute, state.id)
    return {"id": run_id}


async def read_run(
    live: LiveRuntime,
    owner: str,
    run_id: UUID,
    after: int | None = None,
) -> tuple[InvestigationState, tuple[tuple[int, ProgressEvent], ...]]:
    try:
        return await live.store.read_owned(owner, run_id, after)
    except LookupError as error:
        raise HTTPException(404, "Investigation not found.") from error
    except psycopg.Error as error:
        raise HTTPException(503, "Investigation storage is unavailable.") from error


@router.get("/runs/{run_id}", response_model=RunView)
async def get_run(run_id: UUID, owner: Owner, live: Runtime) -> RunView:
    state, _ = await read_run(live, owner[0], run_id)
    return run_view(state, expired=time_ns() > state.deadline_ns)


@router.get("/runs/{run_id}/events")
async def events(
    run_id: UUID,
    request: Request,
    owner: Owner,
    config: SessionConfig,
    live: Runtime,
) -> StreamingResponse:
    cursor = request.headers.get("last-event-id") or request.query_params.get("after")
    if cursor is not None and (
        not cursor.isascii() or not cursor.isdecimal() or len(cursor) > 9
    ):
        raise HTTPException(400, "Invalid progress cursor.")
    after = int(cursor) if cursor is not None else -1
    batch = await read_run(live, owner[0], run_id, after)
    if after > batch[0].revision:
        raise HTTPException(400, "Progress cursor is ahead of this run.")

    async def stream() -> AsyncIterator[str]:
        deadline = monotonic() + 20
        checkpoint = after
        current = batch
        yield "retry: 1000\n\n"
        while monotonic() < deadline and not await request.is_disconnected():
            try:
                current_identity = await identity(request, config)
            except HTTPException:
                yield "event: stream-unavailable\ndata: {}\n\n"
                return
            if current_identity != owner:
                yield "event: session-expired\ndata: {}\n\n"
                return
            state, rows = current
            for sequence, row in rows:
                checkpoint = sequence
                event = event_view(sequence, row).model_dump_json()
                yield f"id: {sequence}\nevent: progress\ndata: {event}\n\n"
            if checkpoint >= state.revision and (
                state.report is not None or time_ns() > state.deadline_ns
            ):
                yield "event: terminal\ndata: {}\n\n"
                return
            await sleep(0.75)
            try:
                current = await read_run(live, owner[0], run_id, checkpoint)
            except HTTPException:
                yield "event: stream-unavailable\ndata: {}\n\n"
                return

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store, no-transform"},
    )
