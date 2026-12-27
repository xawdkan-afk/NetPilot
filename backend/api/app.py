"""Local, single-worker NetPilot dashboard API."""
import asyncio
from contextlib import asynccontextmanager, suppress
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import secrets
import sqlite3
from typing import Annotated
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .models import (Action, Command, Configuration, EventRow, MeasurementRow, Page,
                     Report, Settings, Status, Wan)
from .series import series
from .service import Service
from .storage import Conflict, iso


def window(start: datetime | None = None, end: datetime | None = None):
    end = end or datetime.now(timezone.utc)
    if end.utcoffset() is None or (start and start.utcoffset() is None):
        raise HTTPException(422, "Supply timezone-aware timestamps")
    try:
        end = end.astimezone(timezone.utc)
        start = start.astimezone(timezone.utc) if start else end - timedelta(days=1)
    except OverflowError:
        raise HTTPException(422, "Time range outside the UTC calendar") from None
    if not timedelta(0) < end - start <= timedelta(days=31) or iso(start) >= iso(end):
        raise HTTPException(422, "Use an increasing window of 1 millisecond to 31 days")
    return iso(start), iso(end)


def page(limit: Annotated[int, Query(ge=1, le=200)] = 50,
         cursor: Annotated[int | None, Query(ge=1, le=2**63-1)] = None):
    return limit, cursor


def create_app(directory=None, retention=None, endpoint=None):
    directory = Path(directory or os.environ.get("NETPILOT_DATA", "var/api"))
    days = int(os.environ.get("NETPILOT_RETENTION_DAYS", "30")) if retention is None else retention
    if not 1 <= days <= 365:
        raise ValueError("Retention must be 1..365 days")
    endpoint = endpoint or f"/run/netpilot-api-{os.geteuid()}.sock"

    @asynccontextmanager
    async def lifespan(app):
        if os.geteuid() == 0:
            raise RuntimeError("Run the API as your ordinary WSL user")
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        st = directory.stat()
        if directory.is_symlink() or st.st_uid != os.geteuid() or st.st_mode & 0o077:
            raise RuntimeError("Use a private, operator-owned data directory (0700)")
        with (directory / "api.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            token = directory / "operator.token"
            if not token.exists():
                with open(token, "x", opener=lambda p,f: os.open(p,f,0o600)) as f:
                    f.write(secrets.token_urlsafe(32) + "\n")
            app.state.token = token.read_text().strip()
            if len(app.state.token) < 32 or token.stat().st_mode & 0o077:
                raise RuntimeError("Invalid private token file")
            svc = app.state.service = Service(directory, days, endpoint)
            task = asyncio.create_task(svc.collect())
            try:
                yield
            finally:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
                with svc.store.lock:
                    svc.store.db.close()

    app = FastAPI(title="NetPilot", version="1.0", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"])
    bearer = HTTPBearer(auto_error=False)

    def authorize(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if not credentials or not secrets.compare_digest(credentials.credentials.encode(), app.state.token.encode()):
            raise HTTPException(401, "Operator token required", headers={"WWW-Authenticate":"Bearer"})
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.headers['host']}":
            raise HTTPException(403, "Origin does not match this API")

    @app.exception_handler(sqlite3.Error)
    async def storage_problem(request, exc):
        app.state.service.storage_error = True
        return JSONResponse({"detail": "Storage unavailable"}, status_code=503)

    @app.exception_handler(Conflict)
    async def conflict(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.get("/api/status")
    def status() -> Status:
        return app.state.service.status()

    @app.get("/api/operator", dependencies=[Depends(authorize)])
    def operator():
        """Validate a bearer token without performing a mutation."""
        return {"authenticated": True}

    @app.get("/api/config")
    def configuration() -> Configuration:
        return app.state.service.configuration()

    @app.put("/api/config", dependencies=[Depends(authorize)], status_code=202)
    def configure(value: Settings) -> Settings:
        """Replace desired settings using the revision from GET /api/config."""
        return app.state.service.store.update(value)

    @app.post("/api/actions", dependencies=[Depends(authorize)], status_code=202)
    def request_action(value: Command, response: Response, request: Request) -> Action:
        """Use a fresh UUID per intent. Retrying the same ID returns the original action."""
        svc = app.state.service
        existing = svc.store.action(str(value.id))
        if existing:
            if existing["kind"] != value.kind or existing["profile"] != value.model_dump()["profile"]:
                raise Conflict("Action ID already used")
            response.status_code = 200
            return existing
        state = svc.status()

        def reject(code, reason):
            with svc.store.transaction() as db:
                svc.store.event(db, state["session"], None, iso(), "operator_result",
                                dict(id=str(value.id), kind=value.kind, outcome="rejected", detail=reason))
            raise HTTPException(code, reason)

        if state["stale"] or not state["active_route"]:
            reject(503, "Fresh controller and route observations required")
        expected_session = request.headers.get("x-netpilot-session")
        if expected_session is not None and expected_session != state["session"]:
            reject(409, "Controller session changed")
        if value.profile:
            sim = state["simulation"]
            if not sim:
                reject(503, "Simulation unavailable")
            if not expected_session or value.profile.revision != sim["revision"]:
                reject(409, "Lab session or profile changed. Review current settings.")
        if state["pending_action"]:
            reject(409, "Another operator action is pending")
        config = svc.store.latest(state["session"])["config"]
        ttl = 2*config["interval"] + config["timeout"] + 10
        return svc.store.request(value, state["session"], ttl)

    @app.get("/api/actions/{action_id}")
    def get_action(action_id: UUID) -> Action:
        action = app.state.service.store.action(str(action_id))
        if not action:
            raise HTTPException(404, "Unknown action")
        return action

    @app.get("/api/measurements", response_model_exclude_unset=True)
    def measurements(wan: Wan | None = None, period=Depends(window), paging=Depends(page),
                     bins: Annotated[int | None, Query(ge=1, le=240)] = None) -> Page[MeasurementRow]:
        """Optional bins selects real extrema and state samples in a single bounded chart response."""
        if bins is not None:
            if paging[1] is not None:
                raise HTTPException(422, "Chart projections do not take a cursor")
            return series((directory / "netpilot.sqlite3").absolute(), *period, bins, wan)
        return app.state.service.store.history("measurements", *period, *paging, wan)

    @app.get("/api/events")
    def events(kind: Annotated[str | None, Query(max_length=64)] = None,
               period=Depends(window), paging=Depends(page)) -> Page[EventRow]:
        return app.state.service.store.history("events", *period, *paging, kind)

    @app.get("/api/reports")
    def report(period=Depends(window)) -> Report:
        return app.state.service.store.report(*period)

    @app.get("/api/live", response_class=StreamingResponse,
             responses={200: {"content": {"text/event-stream": {}}}})
    async def live(request: Request):
        """SSE current snapshot, changes and keepalives. Reconnect for a fresh snapshot."""
        async def updates():
            previous = None
            idle = 0
            while not await request.is_disconnected():
                try:
                    data = await asyncio.to_thread(app.state.service.status)
                    current = json.dumps(data, separators=(",", ":"))
                except sqlite3.Error:
                    current = '{"storage":"error","stale":true,"active_route":null}'
                if current != previous:
                    yield f"event: status\ndata: {current}\n\n"
                    previous, idle = current, 0
                elif idle >= 30:
                    yield ": keepalive\n\n"
                    idle = 0
                idle += 1
                await asyncio.sleep(.5)
        return StreamingResponse(updates(), media_type="text/event-stream",
                                 headers={"Cache-Control":"no-store","X-Accel-Buffering":"no"})

    return app


app = create_app()
