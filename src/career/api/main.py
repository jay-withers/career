"""The app. /healthz never touches storage, so a blob blip can't restart it."""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from appkit import csrf, headers, health
from appkit.integrity import IntegrityError
from appkit.mcp import BearerGate, session_manager
from appkit.microsoftsignin import CALLBACK_PATH
from fastapi import Depends, FastAPI, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from fastapi.exception_handlers import (
    http_exception_handler,
    request_validation_exception_handler,
)
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.exceptions import HTTPException
from starlette.routing import Route

from .. import mcp, store, telemetry
from ..settings import optional_secret, secret, settings
from . import deps, forms, routes

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Resolve the passcode at startup; a changed Key Vault value needs a restart."""
    if settings().require_passcode:
        secret("APP-PASSCODE")
    async with app.state.mcp.run():
        yield


def _ready() -> None:
    """Readiness: the cheapest read that proves storage is reachable."""
    store.load_profile()


def _wants_page(request: Request) -> bool:
    """Whether a browser is asking, rather than a probe, a script or a test."""
    return "text/html" in request.headers.get("accept", "")


def create_app() -> FastAPI:
    cfg = settings()
    app = FastAPI(
        title="career",
        description="Career profile, job-opportunity aggregation and market/advancement insights.",
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        # FastAPI's own tracing ignores what telemetry.py excludes, and this query holds a code.
        telemetry={"exclude": lambda scope: scope["path"].startswith(CALLBACK_PATH)},
    )

    # Before headers, so a cross-site refusal carries the security headers too.

    csrf.install(app)

    headers.install(app)

    health.install(app, environment=cfg.environment, ready=_ready)

    # Outside the routers: its own token, never the session cookie.
    app.state.mcp = session_manager("career", instructions=mcp.INSTRUCTIONS, tools=mcp.TOOLS)
    gate = BearerGate(app.state.mcp.handle_request, lambda: optional_secret("MCP-TOKEN"))
    app.router.routes.append(Route("/mcp", gate))

    app.include_router(routes.public)
    app.include_router(routes.router, dependencies=[Depends(deps.require_session)])

    static = routes.STATIC_DIR
    if static.is_dir():
        app.mount("/static", StaticFiles(directory=static), name="static")

    async def refuse(
        request: Request,
        message: str,
        status_code: int,
        *,
        part: str = "",
        form: str | None = None,
    ) -> Response:
        """Say why a form wasn't saved: on the form in a browser, as JSON to anything else."""
        if not _wants_page(request):
            return JSONResponse(status_code=status_code, content={"detail": message})
        posted = await forms.posted(request)
        return await run_in_threadpool(
            routes.refused_page, request, posted, message, status_code, part=part, form=form
        )

    @app.exception_handler(forms.InvalidInput)
    async def _invalid(request: Request, exc: forms.InvalidInput) -> Response:
        """A form value refused before anything was written."""
        return await refuse(request, str(exc), exc.status_code, part=exc.part, form=exc.form)

    @app.exception_handler(IntegrityError)
    async def _broken(request: Request, exc: IntegrityError) -> Response:
        """A change the store refused as breaking the document's rules; nothing was written."""
        # Only the person saving is told more: a job's ID from Google has its title encoded in it.
        lists = sorted({re.split(r"[\[: ]", problem)[0] for problem in exc.problems})
        logger.error("write refused: %d problem(s) in %s", len(exc.problems), ", ".join(lists))
        return await refuse(request, f"Not saved: {exc}", status.HTTP_422_UNPROCESSABLE_CONTENT)

    @app.exception_handler(store.UnconfirmedError)
    async def _unconfirmed(request: Request, exc: store.UnconfirmedError) -> Response:
        logger.warning("can't tell whether a write landed: %s", exc)
        return await refuse(
            request,
            "This may have been saved, but storage isn't answering. Check before trying again.",
            status.HTTP_409_CONFLICT,
        )

    @app.exception_handler(store.ConflictError)
    async def _conflict(request: Request, exc: store.ConflictError) -> Response:
        """A write that lost its race twice: surfaced, as only the person can re-enter it."""
        logger.warning("write lost its race twice: %s", exc)
        return await refuse(
            request,
            "Something else was saving at the same moment, so this was not saved. Try again.",
            status.HTTP_409_CONFLICT,
        )

    @app.exception_handler(RequestValidationError)
    async def _malformed(request: Request, exc: RequestValidationError) -> Response:
        """An address with a query no page here writes."""
        if not _wants_page(request):
            return await request_validation_exception_handler(request, exc)
        return routes.message_page(
            request, "That address can't be opened.", status.HTTP_422_UNPROCESSABLE_CONTENT
        )

    @app.exception_handler(HTTPException)
    async def _http(request: Request, exc: HTTPException) -> Response:
        """An address that isn't a page. A redirect to sign in comes this way too."""
        if exc.status_code < status.HTTP_400_BAD_REQUEST or not _wants_page(request):
            return await http_exception_handler(request, exc)
        back = routes.section(request.url.path)
        if (
            exc.status_code == status.HTTP_405_METHOD_NOT_ALLOWED
            and request.method == "GET"
            and back is not None
        ):
            # A form's own address, opened by hand or by reopening a refused form's tab.
            return RedirectResponse(back, status_code=status.HTTP_303_SEE_OTHER)
        message = (
            "There is no page at this address."
            if exc.status_code == status.HTTP_404_NOT_FOUND
            else "That address can't be opened."
        )
        return routes.message_page(request, message, exc.status_code)

    return app


app = create_app()


def serving() -> FastAPI:
    """`app`, sending to Sentry. Only a server calls this, so importing the module sends nothing."""
    # Here as well as in the CLI: `--reload` serves from a child that only calls this.
    telemetry.configure_logging()
    telemetry.send_errors()
    return app
