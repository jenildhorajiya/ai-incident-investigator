"""Authenticated live controls and bounded, resumable SSE delivery."""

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
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.routing import APIRoute
from pydantic import Field, StringConstraints

from incident_api.investigation.models import (
    InvestigationRequest,
    InvestigationState,
    ProgressEvent,
)
from incident_api.telemetry.models import SECOND_NS, Record, Service, TimeWindow

from .auth import COOKIE, SESSION_SECONDS, DevSessions
from .store import QuotaExhausted
from .views import RunView, event_view, run_view
from .worker import LiveRuntime


class PrivateRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        handler = super().get_route_handler()

        async def validate(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError:
                return JSONResponse({"detail": "Invalid request."}, status_code=422)

        return validate


def sessions() -> DevSessions:
    result = DevSessions.from_env()
    if result is None:
        raise HTTPException(503, "Private live mode is disabled.")
    return result


def runtime() -> LiveRuntime:
    result = LiveRuntime.from_env()
    if result is None:
        raise HTTPException(503, "Live investigation settings are incomplete.")
    return result


SessionConfig = Annotated[DevSessions, Depends(sessions)]


def signed_in(request: Request, config: SessionConfig) -> str:
    owner = config.owner(request.cookies.get(COOKIE, ""))
    if owner is None:
        raise HTTPException(401, "Sign in to use live investigations.")
    return owner


def private_request(request: Request) -> None:
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "Cross-site requests are blocked.")
    content_type = request.headers.get("content-type", "").split(";")[0].lower()
    if request.method == "POST" and content_type != "application/json":
        raise HTTPException(415, "Use application/json.")


router = APIRouter(
    prefix="/api/live",
    dependencies=[Depends(private_request)],
    route_class=PrivateRoute,
)
Owner = Annotated[str, Depends(signed_in)]
Runtime = Annotated[LiveRuntime, Depends(runtime)]


class Login(Record):
    owner: Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,39}$")]
    token: Annotated[str, Field(min_length=1, max_length=256)]


class StartRun(Record):
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)
    ]
    service: Service | None = None
    minutes: Annotated[int, Field(strict=True, ge=1, le=15)] = 5


@router.post("/session")
async def login(
    body: Login, response: Response, config: SessionConfig
) -> dict[str, str]:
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
async def session(owner: Owner) -> dict[str, str]:
    return {"owner": owner}


@router.post("/logout", status_code=204)
async def logout(config: SessionConfig) -> Response:
    response = Response(status_code=204)
    response.delete_cookie(
        COOKIE,
        httponly=True,
        secure=config.secure,
        samesite="strict",
        path="/api/live",
    )
    return response


@router.post("/runs", status_code=202)
async def start(
    body: StartRun,
    owner: Owner,
    live: Runtime,
    tasks: BackgroundTasks,
) -> dict[str, UUID]:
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
    )
    try:
        await live.store.create_owned(owner, live.quota, state)
    except QuotaExhausted as error:
        raise HTTPException(429, "Daily investigation quota reached (UTC).") from error
    except psycopg.Error as error:
        raise HTTPException(503, "Investigation storage is unavailable.") from error
    tasks.add_task(live.execute, state)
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
    state, _ = await read_run(live, owner, run_id)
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
    batch = await read_run(live, owner, run_id, after)
    if after > batch[0].revision:
        raise HTTPException(400, "Progress cursor is ahead of this run.")

    async def stream() -> AsyncIterator[str]:
        deadline = monotonic() + 20
        checkpoint = after
        current = batch
        yield "retry: 1000\n\n"
        while monotonic() < deadline and not await request.is_disconnected():
            if config.owner(request.cookies.get(COOKIE, "")) != owner:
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
                current = await read_run(live, owner, run_id, checkpoint)
            except HTTPException:
                yield "event: stream-unavailable\ndata: {}\n\n"
                return

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no", "Cache-Control": "no-store, no-transform"},
    )
