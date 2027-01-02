"""One entrypoint: `career serve|pipeline|digest|show|seed|backup|restore|selfcheck`.

`seed` refuses to run while the container URLs are set: it writes invented
data. Terraform sets only `args`, never `command`.
"""

from __future__ import annotations

import argparse
import logging
import signal
import sys

from appkit import sentry

from . import telemetry
from .settings import settings

# What Terraform's jobs run.
SCHEDULED = ("pipeline", "digest", "backup")


def _terminate(signum: int, _frame: object) -> None:
    """Turn SIGTERM into an exception, so `finally` blocks (and the telemetry flush) run."""
    raise SystemExit(f"terminated by signal {signum}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="career")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the web application")
    # S104: Container Apps ingress reaches the container over the pod network.
    serve.add_argument("--host", default="0.0.0.0")  # noqa: S104
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--reload", action="store_true", help="reload on edit, for local work")

    sub.add_parser("pipeline", help="fetch listings, match, regenerate insights and guidance")

    digest = sub.add_parser("digest", help="email this week's new matches")
    digest.add_argument(
        "--preview",
        metavar="DIR",
        help="write the email to DIR/digest.html and DIR/digest.txt instead of sending it",
    )

    sub.add_parser("show", help="print the profile and job cache as JSON")

    seed = sub.add_parser(
        "seed", help="write synthetic profile and job data, for local development"
    )
    seed.add_argument(
        "--force", action="store_true", help="overwrite an existing local profile or job cache"
    )

    sub.add_parser("backup", help="copy the profile to R2, encrypted, and verify the copy restores")

    restore = sub.add_parser("restore", help="decrypt a downloaded backup into the local profile")
    restore.add_argument("path", help="path to profile.json.age")
    restore.add_argument("--force", action="store_true", help="replace an existing local profile")

    sub.add_parser(
        "selfcheck", help="check settings, secrets and storage as a job would, doing nothing"
    )

    args = parser.parse_args(argv)

    telemetry.configure_logging()
    # Before the app is imported: the instrumentation patches FastAPI.__init__.
    telemetry.configure(args.command)
    signal.signal(signal.SIGTERM, _terminate)
    if args.command in SCHEDULED and not getattr(args, "preview", None):
        telemetry.send_errors(job=args.command)

    try:
        if args.command == "serve":
            return _serve(args)
        if args.command == "pipeline":
            return _pipeline()
        if args.command == "digest":
            return _digest(args)
        if args.command == "backup":
            from . import backup

            return backup.run()
        if args.command == "restore":
            from . import restore as restoring

            return restoring.run(args.path, force=args.force)
        if args.command == "selfcheck":
            from . import selfcheck

            return selfcheck.run()
        if args.command == "show":
            return _show()
        if args.command == "seed":
            return _seed(args)
    finally:
        telemetry.flush()

    return 1


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    try:
        uvicorn.run(
            "career.api.main:serving",
            factory=True,
            host=args.host,
            port=args.port,
            reload=args.reload,
            # Noise against a tight shared ingestion cap, and Microsoft's code is in the callback's.
            access_log=False,
            # Its loggers then reach the root handler `telemetry` set up.
            log_config=None,
            timeout_graceful_shutdown=telemetry.REQUESTS_SECONDS,
        )
    finally:
        sentry.flush(telemetry.FLUSH_SECONDS * 1000)
    return 0


def _pipeline() -> int:
    from .pipeline import run_pipeline

    result = run_pipeline()
    logging.getLogger("career").info("pipeline recorded %d cached listing(s)", len(result.listings))
    return 0


def _digest(args: argparse.Namespace) -> int:
    from datetime import UTC, datetime

    from .digest import build_digest, send_digest

    if args.preview:
        import pathlib

        from . import store

        profile, _ = store.load_profile()
        jobs, _ = store.load_jobs()
        digest = build_digest(profile, jobs, datetime.now(UTC))
        out = pathlib.Path(args.preview)
        out.mkdir(parents=True, exist_ok=True)
        (out / "digest.html").write_text(digest.html)
        (out / "digest.txt").write_text(digest.text)
        print(f"{digest.subject}\n-> {out / 'digest.html'}")
        return 0

    send_digest()
    return 0


def _show() -> int:
    from . import store

    profile, _ = store.load_profile()
    jobs, _ = store.load_jobs()
    print(profile.to_json())
    print(jobs.to_json())
    return 0


def _seed(args: argparse.Namespace) -> int:
    from . import store
    from .seed import synthetic_jobs, synthetic_profile

    cfg = settings()
    if cfg.profile_container_url or cfg.jobs_container_url:
        print(
            "error: PROFILE_CONTAINER_URL/JOBS_CONTAINER_URL is set — seed data is for the "
            "local-file fallback only (see `make seed`). Unset them and retry.",
            file=sys.stderr,
        )
        return 1

    existing, _ = store.load_profile()
    if not args.force and (existing.roles or existing.certifications or existing.extra_skills):
        print(
            "error: the local profile already has data; pass --force to overwrite it.",
            file=sys.stderr,
        )
        return 1

    profile = synthetic_profile()
    jobs = synthetic_jobs(profile)
    store.save_profile(profile)
    store.save_jobs(jobs)
    logging.getLogger("career").info(
        "seeded: %d role(s), %d certification(s), %d job listing(s)",
        len(profile.roles),
        len(profile.certifications),
        len(jobs.listings),
    )
    return 0
