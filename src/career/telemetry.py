"""Logging, errors and page timings sent to Sentry, and Application Insights, flushed before exit.

Application Insights is off without `APPLICATIONINSIGHTS_CONNECTION_STRING`. It is
narrower than the distro's defaults for the shared ingestion quota: only the `career`
logger, no performance counters or live metrics, and the probes aren't traced. Nor is
Microsoft's callback or SerpApi, as a trace has the query string and so the code or
key in it.
"""

from __future__ import annotations

import atexit
import logging
import os
import queue
import sys
import threading
import time
from types import TracebackType
from typing import Any

from appkit import sentry

from .settings import on_container_app, optional_secret, settings
from .tracebacks import WithoutMessages

logger = logging.getLogger(__name__)

# Stopping: how long open requests get, then Sentry, then Application Insights.
# Container Apps allows 30 in all.
REQUESTS_SECONDS = 12
FLUSH_SECONDS = 3
INSIGHTS_SECONDS = 8

# How long starting up waits for Key Vault to hand over the DSN.
DSN_SECONDS = 10

_configured = False


def _log_uncaught(
    kind: type[BaseException], exc: BaseException, trace: TracebackType | None
) -> None:
    logging.critical("uncaught %s", kind.__name__, exc_info=(kind, exc, trace))


def configure_logging() -> None:
    """Send every logger to stdout, on Container Apps without any exception's message."""
    handler = logging.StreamHandler(sys.stdout)
    if on_container_app():
        handler.addFilter(WithoutMessages())
        sys.excepthook = _log_uncaught
    logging.basicConfig(
        level=getattr(logging, settings().log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)-7s %(name)s %(message)s",
        handlers=[handler],
    )
    for noisy in (
        "httpx",
        "httpcore",
        "azure.core.pipeline.policies.http_logging_policy",
        "azure.identity",
    ):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def configure(role: str) -> bool:
    """Set up tracing, metrics and log export. Returns whether it was enabled.

    Must run before FastAPI is imported, or the app is silently never traced.
    """
    global _configured

    if _configured:
        return True

    connection_string = settings().applicationinsights_connection_string
    if not connection_string:
        return False

    os.environ.setdefault(
        "OTEL_PYTHON_FASTAPI_EXCLUDED_URLS", "healthz,readyz,login/microsoft/callback"
    )
    # SerpApi takes its key in the query.
    os.environ.setdefault("OTEL_PYTHON_HTTPX_EXCLUDED_URLS", r"serpapi\.com")

    # Lazy, so the tests need neither the SDK nor a connection string.
    from azure.monitor.opentelemetry import configure_azure_monitor
    from opentelemetry.sdk.resources import Resource

    configure_azure_monitor(
        connection_string=connection_string,
        logger_name="career",
        enable_live_metrics=False,
        enable_performance_counters=False,
        resource=Resource.create(
            {
                "service.name": f"career-{role}",
                "service.version": os.environ.get("IMAGE_TAG", "unknown"),
                "deployment.environment": settings().environment,
            }
        ),
    )

    for handler in logging.getLogger("career").handlers:
        handler.addFilter(WithoutMessages())
        # Python flushes each as it exits, and OpenTelemetry's waits for Azure with no limit.
        handler.flush = lambda: None  # type: ignore[method-assign]

    _configured = True
    logger.info("application insights enabled for %s", role)
    return True


def flush() -> None:
    """Push buffered telemetry before exit, as a scaled-to-zero replica is stopped. Never raises."""
    if not _configured:
        return

    from opentelemetry import _logs, metrics, trace

    def push(provider: Any) -> None:
        try:
            provider.force_flush()
        except Exception as exc:
            logger.warning("flushing telemetry failed: %s", type(exc).__name__)

    providers: tuple[Any, ...] = (
        trace.get_tracer_provider(),
        _logs.get_logger_provider(),
        metrics.get_meter_provider(),
    )
    until = time.monotonic() + INSIGHTS_SECONDS
    pushes = []
    for provider in providers:
        if not hasattr(provider, "force_flush"):
            continue
        # Or it waits up to 30 seconds more as Python exits.
        atexit.unregister(provider.shutdown)
        # In threads, as OpenTelemetry ignores the timeout it is given.
        pushes.append(threading.Thread(target=push, args=(provider,), daemon=True))
        pushes[-1].start()
    for thread in pushes:
        thread.join(max(0, until - time.monotonic()))


def _dsn() -> str:
    """The stored DSN, or "". Raises if Key Vault refuses, or takes longer than `DSN_SECONDS`."""
    found: queue.SimpleQueue[str | Exception] = queue.SimpleQueue()

    def read() -> None:
        try:
            found.put(optional_secret("SENTRY-DSN") or "")
        except Exception as exc:
            found.put(exc)

    # Its library can wait many minutes, so it is left behind rather than waited for.
    threading.Thread(target=read, daemon=True).start()
    try:
        answer = found.get(timeout=DSN_SECONDS)
    except queue.Empty:
        raise TimeoutError from None
    if isinstance(answer, Exception):
        raise answer
    return answer


def send_errors(job: str = "") -> None:
    """Send our errors and page timings to Sentry, from Container Apps only.

    `job` names a scheduled job, which sends only errors.
    """
    if not on_container_app():
        return
    try:
        dsn = _dsn()
    except Exception as exc:
        # The type alone: a message could quote the DSN.
        logger.warning("Sentry is off: %s", type(exc).__name__)
        return
    sentry.configure(
        service="career",
        version=os.environ.get("IMAGE_TAG", "").strip() or "unknown",
        cloud="azure",
        environment=settings().environment,
        dsn=dsn,
        # The MCP SDK catches a crashed tool and logs it itself.
        loggers=["career", "mcp.server.mcpserver"],
        job=job,
        timings=True,
    )
