"""Errors and page timings sent to Sentry, with a stand-in for it on localhost."""

from __future__ import annotations

import base64
import logging
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import httpx2
import pytest
from appkit import keyvault, sentry, testing
from appkit.integrity import IntegrityError
from azure.core.exceptions import ClientAuthenticationError
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from career import cli, store, telemetry
from career.api import forms, routes
from career.api.main import create_app
from career.model import (
    Certification,
    JobListing,
    JobPreferences,
    JobsDocument,
    Profile,
    Role,
)
from career.tracebacks import WithoutMessages

from .conftest import _clear
from .fake_sentry import KEY, FakeSentry
from .test_api import login_data

TYPED = "Zqmarker"

PROFILE = Profile(
    roles=(Role(company=f"{TYPED} Ltd", title=f"{TYPED} Engineer", started=date(2020, 1, 1)),),
    certifications=(Certification(name=TYPED, issuing_org=TYPED),),
    preferences=JobPreferences(desired_titles=(f"{TYPED} Lead",), home_location=f"{TYPED} Town"),
)


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeSentry]:
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    fake = FakeSentry()
    yield fake
    fake.close()


@pytest.fixture(autouse=True)
def reset(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Undo what appkit.sentry changes in the process."""
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(threading, "excepthook", threading.excepthook)
    names = ("career", "appkit", "mcp.server.mcpserver")
    before = {name: list(logging.getLogger(name).handlers) for name in names}
    yield
    for name, handlers in before.items():
        logging.getLogger(name).handlers = handlers
    if sentry._reporter:
        sentry._reporter.client.close(timeout=0)
    sentry._reporter = None


@pytest.fixture
def deployed(monkeypatch: pytest.MonkeyPatch, fake: FakeSentry) -> FakeSentry:
    """Settings as on Container Apps, with a profile stored."""
    for name, value in {
        "CONTAINER_APP_NAME": "ca-career-dev",
        "ENVIRONMENT": "staging",
        "IMAGE_TAG": "v1.2.3",
        "SENTRY_DSN": fake.dsn,
    }.items():
        monkeypatch.setenv(name, value)
    _clear()
    store.save_profile(PROFILE)
    return fake


@pytest.fixture
def visitor(deployed: FakeSentry) -> Iterator[TestClient]:
    """Signed in to the deployed app."""
    telemetry.send_errors()
    with TestClient(create_app(), base_url="https://testserver") as client:
        signed_in = client.post(
            "/login", data=login_data(client, "test-passcode"), follow_redirects=False
        )
        assert signed_in.status_code == 303
        yield client


def test_a_crashed_page_is_one_event_with_its_route_and_nothing_else_from_the_request(
    deployed: FakeSentry, visitor: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: object) -> None:
        raise ValueError(f"can't show {TYPED}")

    monkeypatch.setattr("career.api.routes.store.update_profile", broken)
    answer = visitor.post(
        "/profile/roles/some-mark/delete?q=query-value",
        headers={"User-Agent": "agent-value", "X-Forwarded-For": "203.0.113.9"},
    )
    assert answer.status_code == 500
    sentry.flush()
    assert len(deployed.events()) == 1
    (event,) = deployed.events()
    assert event["tags"] == {"service": "career", "cloud": "azure"}
    assert event["release"] == "career@v1.2.3"
    assert event["environment"] == "staging"
    assert event["transaction"] == "POST /profile/roles/{mark}/delete"
    crash = event["exception"]["values"][-1]
    assert crash["type"] == "ValueError"
    assert crash["stacktrace"]["frames"][-1]["function"].endswith("broken")
    private = [TYPED, "some-mark", "query-value", "agent-value", "203.0.113.9"]
    cookies = list(visitor.cookies.values())
    assert cookies
    assert [value for value in [*private, *cookies] if value in deployed.raw()] == []


def test_a_page_is_timed_by_its_route_with_nothing_from_the_request(
    deployed: FakeSentry, visitor: TestClient
) -> None:
    (role,) = forms.marks(PROFILE.roles)
    visitor.cookies.set("marked", "cookie-value")
    answer = visitor.post(
        f"/profile/roles/{role}?q=query-value",
        data={"company": TYPED, "title": TYPED, "started": "2020-01-01"},
        headers={"User-Agent": "agent-value", "X-Forwarded-For": "203.0.113.9"},
        follow_redirects=False,
    )
    assert answer.status_code == 303
    sentry.flush()
    (timing,) = [t for t in deployed.timings() if t["transaction"] == "POST /profile/roles/{mark}"]
    assert timing["tags"] == {"service": "career", "cloud": "azure"}
    assert timing["contexts"]["trace"]["data"] == {"http.response.status_code": 303}
    assert timing["timestamp"] > timing["start_timestamp"]
    cookies = list(visitor.cookies.values())
    assert "cookie-value" in cookies
    private = [TYPED, role, "query-value", "agent-value", "203.0.113.9", *cookies]
    assert [value for value in private if value in deployed.raw()] == []


def test_probes_static_files_and_the_sign_in_callback_are_not_timed(
    deployed: FakeSentry, visitor: TestClient
) -> None:
    sentry.flush()
    before = len(deployed.timings())
    assert visitor.get("/static/app.css").status_code == 200
    for path in (
        "/healthz",
        "/readyz",
        "/manifest.json",
        "/login/microsoft/callback?code=code-value",
        "/no-such-page",
    ):
        visitor.get(path, follow_redirects=False)
    visitor.get("/profile")
    sentry.flush()
    assert [timing["transaction"] for timing in deployed.timings()[before:]] == ["GET /profile"]


def call_tool(client: httpx2.Client, tool: str, **arguments: object) -> dict[str, Any]:
    answer: dict[str, Any] = client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": tool, "arguments": arguments},
        },
        headers={"Accept": "application/json", "Authorization": "Bearer test-mcp-token"},
    ).json()
    return answer


def test_a_crashed_mcp_tool_is_one_event_without_its_arguments_or_the_exceptions_text(
    deployed: FakeSentry, visitor: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: object) -> None:
        raise ValueError(f"can't find {TYPED}")

    monkeypatch.setenv("MCP_TOKEN", "test-mcp-token")
    monkeypatch.setattr("career.mcp.store.load_jobs", broken)
    answer = call_tool(visitor, "job_listing", source="google", external_id="zz-argument")
    assert answer["result"]["isError"] is True
    sentry.flush()
    assert len(deployed.events()) == 1
    (event,) = deployed.events()
    assert event["logentry"] == {"message": "Tool %r raised an unexpected exception"}
    crash = event["exception"]["values"][0]
    assert crash["type"] == "ValueError"
    assert crash["stacktrace"]["frames"][-1]["function"].endswith("broken")
    private = [TYPED, "zz-argument", "test-mcp-token"]
    assert [value for value in private if value in deployed.raw()] == []


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("job_listing", {"source": TYPED, "external_id": TYPED}),
        ("job_listings", {"limit": TYPED}),
        ("no_such_tool", {}),
    ],
    ids=["unknown job", "invalid", "unknown tool"],
)
def test_what_a_caller_gets_wrong_at_mcp_makes_no_event(
    deployed: FakeSentry,
    visitor: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    tool: str,
    arguments: dict[str, str],
) -> None:
    caplog.set_level(logging.INFO)
    monkeypatch.setenv("MCP_TOKEN", "test-mcp-token")
    answer = call_tool(visitor, tool, **arguments)
    assert "error" in answer or answer["result"]["isError"] is True
    sentry.flush()
    assert deployed.events() == []
    assert TYPED not in caplog.text


# What a job's ID from SerpApi decodes to has the job's title, and can have the place searched.
JOB_ID = base64.b64encode(f'{{"job_title": "{TYPED}"}}'.encode()).decode()


def test_a_refused_save_logs_which_lists_are_wrong_and_tells_only_the_person_more(
    deployed: FakeSentry,
    visitor: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    problems = [
        f"listings (source google, id {JOB_ID}): stored 2 times",
        "roles[0]: ends before it starts",
        "preferences.min_salary: not a non-negative number",
    ]

    def refuse(*_args: object) -> None:
        raise IntegrityError(problems)

    monkeypatch.setattr("career.api.routes.store.update_profile", refuse)
    answer = visitor.post("/profile/skills", data={"add_extra": TYPED})
    assert answer.status_code == 422
    assert all(problem in answer.json()["detail"] for problem in problems)
    (line,) = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert line == "write refused: 3 problem(s) in listings, preferences.min_salary, roles"
    sentry.flush()
    (event,) = deployed.events()
    assert event["logentry"] == {"message": "write refused: %d problem(s) in %s"}
    assert [value for value in (TYPED, JOB_ID) if value in deployed.raw()] == []


def _writes(profile: Profile) -> list[tuple[str, dict[str, str]]]:
    """A form for each route that writes, with something recognisable in every box."""
    (role,), (cert,) = forms.marks(profile.roles), forms.marks(profile.certifications)
    a_role = {"company": TYPED, "title": TYPED, "started": "2020-01-01", "location": TYPED}
    a_cert = {"name": TYPED, "issuing_org": TYPED, "credential_id": TYPED}
    boxes = forms.boxes(profile.preferences)
    preferences = {**boxes, **{f"was_{name}": value for name, value in boxes.items()}}
    return [
        ("/profile/skills", {"add_extra": TYPED}),
        ("/profile/preferences", {**preferences, "desired_titles": TYPED}),
        ("/profile/roles", {**a_role, "description": TYPED}),
        (f"/profile/roles/{role}", a_role),
        (f"/profile/roles/{role}/delete", {}),
        ("/profile/certifications", a_cert),
        (f"/profile/certifications/{cert}", a_cert),
        (f"/profile/certifications/{cert}/delete", {}),
        ("/jobs/status", {"source": "google", "external_id": JOB_ID, "new_status": "applied"}),
        ("/jobs/refresh", {}),
        ("/insights/refresh", {}),
    ]


def test_a_crashed_save_sends_and_logs_nothing_typed_or_stored_and_a_good_one_sends_nothing(
    deployed: FakeSentry,
    visitor: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    # As the handler for Azure's logs has.
    caplog.handler.addFilter(WithoutMessages())
    monkeypatch.setattr(sentry, "_PER_WINDOW", 1000)
    jobs = JobsDocument(
        listings=(
            JobListing(
                source="google",
                external_id=JOB_ID,
                title=TYPED,
                company=TYPED,
                location=TYPED,
                url="",
                description=TYPED,
                posted_date=None,
                fetched_at=datetime.now(UTC),
            ),
        )
    )

    def crash(_url: str, _blob: str, _path: str, body: str, _etag: str | None) -> None:
        raise ValueError(body)

    for action, form in _writes(PROFILE):
        store.save_profile(PROFILE)
        store.save_jobs(jobs)
        with monkeypatch.context() as broken:
            broken.setattr(store, "_save", crash)
            assert visitor.post(action, data=form).status_code == 500, action
        sentry.flush()
        before = len(deployed.events())
        answer = visitor.post(action, data=form, follow_redirects=False)
        assert answer.status_code == 303, action
        sentry.flush()
        assert len(deployed.events()) == before, action
    posts = {
        f"POST {route.path}"
        for route in routes.router.routes
        if isinstance(route, APIRoute) and "POST" in (route.methods or ())
    }
    assert posts - {event["transaction"] for event in deployed.events()} == set()
    assert posts - {timing["transaction"] for timing in deployed.timings()} == set()
    assert "ValueError" in caplog.text
    for private in (TYPED, JOB_ID):
        assert private not in deployed.raw()
        assert private not in caplog.text


def test_off_container_apps_nothing_is_sent_and_the_stored_dsn_is_left_unread(
    deployed: FakeSentry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("CONTAINER_APP_NAME")
    reads: list[str] = []
    monkeypatch.setattr(telemetry, "optional_secret", reads.append)
    telemetry.send_errors()
    assert reads == []
    assert sentry._reporter is None


def test_a_dsn_that_cant_be_read_costs_one_warning_naming_only_the_reason(
    deployed: FakeSentry, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def refuse(name: str, **_options: object) -> str:
        raise ClientAuthenticationError(f"refused {name} {deployed.dsn}")

    monkeypatch.setattr(keyvault, "resolve_optional", refuse)
    telemetry.send_errors()
    assert [(r.levelname, r.getMessage()) for r in caplog.records] == [
        ("WARNING", "Sentry is off: ClientAuthenticationError")
    ]
    assert sentry._reporter is None


def test_a_key_vault_that_hangs_delays_the_start_only_briefly(
    deployed: FakeSentry, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    answered = threading.Event()

    def hang(*_args: object, **_options: object) -> str:
        answered.wait(3)
        return deployed.dsn

    monkeypatch.setattr(keyvault, "resolve_optional", hang)
    monkeypatch.setattr(telemetry, "DSN_SECONDS", 0.2)
    started = time.monotonic()
    telemetry.send_errors()
    assert time.monotonic() - started < 2
    answered.set()
    assert [(r.levelname, r.getMessage()) for r in caplog.records] == [
        ("WARNING", "Sentry is off: TimeoutError")
    ]
    assert sentry._reporter is None


@pytest.mark.parametrize(
    ("dsn", "warnings"),
    [
        ("", []),
        (f"not a dsn {KEY}", ["Sentry is off: BadDsn"]),
        (f"http://{KEY}@127.0.0.1:1/42", []),
    ],
    ids=["none", "bad", "down"],
)
def test_pages_work_without_a_usable_sentry_and_the_dsn_is_never_logged(
    deployed: FakeSentry,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    dsn: str,
    warnings: list[str],
) -> None:
    monkeypatch.setenv("SENTRY_DSN", dsn)
    _clear()
    telemetry.send_errors()
    with TestClient(create_app(), base_url="https://testserver") as client:
        assert client.get("/readyz").status_code == 200
        client.post("/login", data=login_data(client, "test-passcode"))
        logging.getLogger("career").error("for Sentry")
        for page in ("/", *routes.SECTIONS):
            assert client.get(page).status_code == 200, page
        saved = client.post("/profile/preferences", data={"desired_titles": "Engineer"})
        assert saved.status_code < 500
    about_sentry = [r.getMessage() for r in caplog.records if "Sentry is" in r.getMessage()]
    assert about_sentry == warnings
    assert KEY not in caplog.text


@pytest.fixture
def slow() -> Iterator[Callable[[float], FakeSentry]]:
    """Starts a stand-in that takes so many seconds to answer."""
    started: list[FakeSentry] = []

    def start(seconds: float) -> FakeSentry:
        started.append(FakeSentry(seconds))
        return started[-1]

    yield start
    for fake in started:
        fake.close()


def unreadable(path: Path) -> Path:
    """A stored profile with a name where a date goes, which Python's error quotes."""
    path.write_text(f'{{"roles": [{{"company": "A", "title": "B", "started": "{TYPED}"}}]}}')
    return path


@contextmanager
def serving(
    tmp_path: Path, dsn: str, **env: str
) -> Iterator[tuple[httpx2.Client, subprocess.Popen[bytes], Path]]:
    """The app served as on Container Apps: a client for it, its process, and what it logs."""
    port, output = testing.free_port(), tmp_path / "output"
    container = {
        "CONTAINER_APP_NAME": "ca-career-dev",
        "REQUIRE_PASSCODE": "false",
        "LOCAL_PROFILE_PATH": str(unreadable(tmp_path / "unreadable.json")),
        "SENTRY_DSN": dsn,
        "NO_PROXY": "127.0.0.1",
    }
    with output.open("w") as out:
        process = subprocess.Popen(
            [testing.console_script("career"), "serve", "--port", str(port)],
            env={**os.environ, **container, **env},
            stdout=out,
            stderr=subprocess.STDOUT,
        )
    until = time.monotonic() + 30
    try:
        # trust_env: never through a proxy.
        with httpx2.Client(
            base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=60
        ) as client:
            while True:
                try:
                    client.get("/healthz")
                    break
                except httpx2.TransportError:
                    if time.monotonic() > until or process.poll() is not None:
                        pytest.fail(f"it never answered: {output.read_text()}")
                    time.sleep(0.05)
            yield client, process, output
    finally:
        process.kill()
        process.wait()


def served(tmp_path: Path, dsn: str, **env: str) -> tuple[str, float]:
    """Serve, open a page that breaks, and stop with SIGTERM: the logs, and the seconds to stop."""
    with serving(tmp_path, dsn, **env) as (client, process, output):
        assert client.get("/profile/roles").status_code == 500
        stopping = time.monotonic()
        process.send_signal(signal.SIGTERM)
        process.wait(timeout=120)
        return output.read_text(), time.monotonic() - stopping


def test_a_served_page_that_breaks_is_sent(
    tmp_path: Path, slow: Callable[[float], FakeSentry]
) -> None:
    fake = slow(0)
    output, _ = served(tmp_path, fake.dsn)
    assert [event["transaction"] for event in fake.events()] == ["GET /profile/roles"]
    assert "ValueError" in output
    assert TYPED not in output


def test_a_line_sent_to_application_insights_leaves_out_an_exceptions_message(
    tmp_path: Path, slow: Callable[[float], FakeSentry]
) -> None:
    """Saving works and scoring the jobs again doesn't, which is logged with the exception."""
    azure, profile, jobs = slow(0), tmp_path / "profile.json", tmp_path / "jobs.json"
    jobs.write_text(
        f'{{"listings": [{{"source": "a", "external_id": "b", "fetched_at": "{TYPED}"}}]}}'
    )
    env = {"LOCAL_PROFILE_PATH": str(profile), "LOCAL_JOBS_PATH": str(jobs)}
    with serving(tmp_path, "", **env, **application_insights(azure)) as (client, process, output):
        saved = client.post("/profile/skills", data={"extra": "Azure"})
        assert saved.status_code == 303
        process.send_signal(signal.SIGTERM)
        process.wait(timeout=30)
        assert TYPED not in output.read_text()
    sent = azure.raw()
    assert "the jobs were not scored again" in sent
    assert "ExceptionData" in sent
    assert "in from_dict" in sent
    assert TYPED not in sent


def test_what_is_still_being_sent_arrives_when_the_app_is_stopped(
    tmp_path: Path, slow: Callable[[float], FakeSentry]
) -> None:
    # Longer than the page itself waits.
    fake = slow(3)
    served(tmp_path, fake.dsn)
    assert [event["transaction"] for event in fake.events()] == ["GET /profile/roles"]


def test_importing_the_app_sends_nothing(fake: FakeSentry) -> None:
    code = """
import logging
from appkit import sentry
import career.api.main
logging.getLogger("career").error("imported")
sentry.flush()
"""
    env = {"CONTAINER_APP_NAME": "ca-career-dev", "SENTRY_DSN": fake.dsn}
    subprocess.run([sys.executable, "-c", code], env={**os.environ, **env}, check=True)
    assert fake.events() == []


def test_a_sentry_that_hangs_holds_up_stopping_only_for_the_one_flush(
    tmp_path: Path, slow: Callable[[float], FakeSentry]
) -> None:
    _, seconds = served(tmp_path, slow(20).dsn)
    # The SDK times its flush by the wall clock, which WSL can set back a second or more.
    assert seconds < telemetry.FLUSH_SECONDS + 5


def application_insights(endpoint: FakeSentry) -> dict[str, str]:
    """Settings that send Application Insights' data to `endpoint`, and nothing to Azure."""
    url = endpoint.dsn.replace(f"{KEY}@", "").removesuffix("42")
    return {
        "APPLICATIONINSIGHTS_CONNECTION_STRING": (
            "InstrumentationKey=00000000-0000-0000-0000-000000000000;"
            f"IngestionEndpoint={url};LiveEndpoint={url}"
        ),
        "APPLICATIONINSIGHTS_STATSBEAT_DISABLED_ALL": "true",
        "APPLICATIONINSIGHTS_CONTROLPLANE_DISABLED": "true",
        "OTEL_EXPERIMENTAL_RESOURCE_DETECTORS": "otel",
        "OTEL_TRACES_SAMPLER": "microsoft.fixed_percentage",
        "OTEL_TRACES_SAMPLER_ARG": "1.0",
    }


BOTH = """
import os, urllib.request

from career import telemetry
assert telemetry.configure("serve")

import httpx, requests
from appkit import sentry
from fastapi.testclient import TestClient

from career.api import routes
from career.api.main import serving

url = os.environ["OUTSIDE"]
def refresh(**_):
    assert httpx.post(f"{url}/httpx?q=query-value", content=b"a").json() == {}
    assert requests.post(f"{url}/requests?q=query-value", data=b"a").json() == {}
    with urllib.request.urlopen(f"{url}/urllib?q=query-value", data=b"a") as answer:
        assert answer.read() == b"{}"

routes.run_pipeline = refresh
with TestClient(serving(), base_url="https://testserver") as client:
    refreshed = client.post("/jobs/refresh", follow_redirects=False)
    assert refreshed.status_code == 303, refreshed.text
sentry.flush()
telemetry.flush()
"""


def test_page_timings_and_application_insights_each_get_a_page_and_every_call_it_makes(
    slow: Callable[[float], FakeSentry],
) -> None:
    fake, azure, outside = slow(0), slow(0), slow(0)
    # By name, as calls to Sentry's own host are left out.
    url = f"http://localhost:{outside.dsn.rpartition(':')[2].removesuffix('/42')}"
    container = {
        "CONTAINER_APP_NAME": "ca-career-dev",
        "REQUIRE_PASSCODE": "false",
        "SENTRY_DSN": fake.dsn,
        "OUTSIDE": url,
        "NO_PROXY": "127.0.0.1,localhost",
    }
    done = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", BOTH],
        env={**os.environ, **container, **application_insights(azure)},
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert len(outside.bodies) == 3

    (timing,) = fake.timings()
    assert timing["transaction"] == "POST /jobs/refresh"
    assert [(call["description"], call["status"]) for call in timing["spans"]] == [
        ("POST localhost", "ok")
    ] * 3
    assert "query-value" not in fake.raw()

    traced = azure.raw()
    assert "POST /jobs/refresh" in traced
    for library in ("httpx", "requests", "urllib"):
        assert traced.count(f'"{url}/{library}?q=query-value"') == 1, library


def test_an_application_insights_that_hangs_leaves_time_to_stop(
    tmp_path: Path, slow: Callable[[float], FakeSentry]
) -> None:
    _, seconds = served(tmp_path, "", **application_insights(slow(20)))
    assert seconds < 15


def test_a_request_that_never_ends_holds_up_stopping_only_so_long(tmp_path: Path) -> None:
    with serving(tmp_path, "") as (client, process, output):
        with socket.create_connection(("127.0.0.1", client.base_url.port or 0)) as half_sent:
            half_sent.sendall(
                b"POST /login HTTP/1.1\r\nHost: a\r\nContent-Length: 9\r\n"
                b"Content-Type: application/x-www-form-urlencoded\r\n\r\n"
            )
            time.sleep(1)
            stopping = time.monotonic()
            process.send_signal(signal.SIGTERM)
            process.wait(timeout=30)
        assert time.monotonic() - stopping < telemetry.REQUESTS_SECONDS + 5, output.read_text()


def test_stopping_fits_in_the_30_seconds_container_apps_allows() -> None:
    allowed = telemetry.REQUESTS_SECONDS + telemetry.FLUSH_SECONDS + telemetry.INSIGHTS_SECONDS
    assert allowed <= 30 - 5
    terraform = "".join(
        path.read_text() for path in (Path(__file__).parents[1] / "terraform").glob("*.tf")
    )
    assert "termination_grace_period_seconds" not in terraform


def run_job(tmp_path: Path, dsn: str, *args: str, **env: str) -> tuple[int, str, float]:
    """Run the command as its Container Apps job does: its exit code, output and seconds."""
    job = {
        "CONTAINER_APP_JOB_NAME": "caj-career-dev",
        "LOCAL_PROFILE_PATH": str(unreadable(tmp_path / "unreadable.json")),
        "RESEND_API_KEY": "test-resend-key",
        "DIGEST_TO": "zz@example.com",
        "SENTRY_DSN": dsn,
        "NO_PROXY": "127.0.0.1",
    }
    started = time.monotonic()
    done = subprocess.run(
        [testing.console_script("career"), *args],
        env={**os.environ, **job, **env},
        capture_output=True,
        text=True,
        timeout=60,
    )
    return done.returncode, done.stdout + done.stderr, time.monotonic() - started


@pytest.mark.parametrize("job", ["digest", "pipeline"])
def test_a_job_that_crashes_sends_one_event_with_its_name_before_it_exits(
    tmp_path: Path, slow: Callable[[float], FakeSentry], job: str
) -> None:
    fake = slow(1)
    code, output, _ = run_job(tmp_path, fake.dsn, job)
    assert code == 1
    assert "CRITICAL root uncaught " in output
    assert "ValueError" in output
    assert TYPED not in output
    (event,) = fake.events()
    assert event["tags"] == {"service": "career", "cloud": "azure", "job": job}
    crash = event["exception"]["values"]
    assert [value["type"] for value in crash] == ["ValueError", "UnreadableError"]
    assert TYPED not in fake.raw()


def test_a_job_that_logs_an_error_sends_one_event_with_its_name_before_it_exits(
    tmp_path: Path, slow: Callable[[float], FakeSentry]
) -> None:
    fake = slow(1)
    code, output, _ = run_job(tmp_path, fake.dsn, "backup")
    assert code == 1
    assert "backup: not configured, BACKUP_BUCKET" in output
    (event,) = fake.events()
    assert event["tags"]["job"] == "backup"
    assert event["logentry"] == {"message": "backup: %s"}


def test_every_job_terraform_schedules_sends_its_errors() -> None:
    jobs = Path(__file__).parents[1].glob("terraform/main.container-apps-job*.tf")
    scheduled = [re.search(r'args\s*=\s*\["(\w+)"\]', job.read_text()) for job in jobs]
    assert sorted(found.group(1) for found in scheduled if found) == sorted(cli.SCHEDULED)


@pytest.mark.parametrize(
    "args",
    [
        ("selfcheck",),
        ("show",),
        ("seed",),
        ("restore", "no-such.json.age"),
        ("digest", "--preview", "preview"),
    ],
    ids=lambda args: args[0],
)
def test_any_other_command_sends_nothing_however_it_fails(
    tmp_path: Path, fake: FakeSentry, args: tuple[str, ...]
) -> None:
    code, _, _ = run_job(tmp_path, fake.dsn, *args)
    assert code != 0
    assert fake.bodies == []


def test_a_sentry_that_hangs_costs_a_failing_job_only_the_flush(
    tmp_path: Path, slow: Callable[[float], FakeSentry]
) -> None:
    code, output, seconds = run_job(tmp_path, slow(20).dsn, "backup")
    assert code == 1
    assert "backup: not configured" in output
    assert seconds < 5 + 5


def test_a_failing_job_exits_in_time_with_sentry_and_application_insights_both_hanging(
    tmp_path: Path, slow: Callable[[float], FakeSentry]
) -> None:
    hanging = slow(40)
    code, _, seconds = run_job(tmp_path, hanging.dsn, "backup", **application_insights(hanging))
    assert code == 1
    assert seconds < telemetry.INSIGHTS_SECONDS + 5 + 10


@pytest.mark.parametrize("dsn", ["", f"not a dsn {KEY}", f"http://{KEY}@127.0.0.1:1/42"])
def test_a_job_fails_as_before_without_a_usable_sentry(tmp_path: Path, dsn: str) -> None:
    code, output, _ = run_job(tmp_path, dsn, "backup")
    assert code == 1
    assert "backup: not configured" in output
    assert KEY not in output
