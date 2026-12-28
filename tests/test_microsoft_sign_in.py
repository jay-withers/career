"""Signing in with Microsoft, beside the passcode. appkit tests the flow itself."""

from __future__ import annotations

import logging
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from urllib.error import URLError

import pytest
from appkit import microsoftsignin
from fastapi.testclient import TestClient
from starlette.routing import Route

from career import settings as settings_module
from career.api import deps, routes
from career.api.main import create_app

from . import fake_microsoft
from .fake_microsoft import APP_URL, PERSON, STRANGER, set_up, start
from .test_api import login_data

BUTTON = f'href="{APP_URL}/login/microsoft"'
FAILED = "Signing in with Microsoft didn&#39;t work. Try again, or use the passcode."


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(), base_url="https://testserver")


@pytest.fixture
def allowed(monkeypatch: pytest.MonkeyPatch) -> None:
    set_up(monkeypatch)


# --- the sign-in page ---------------------------------------------------------


@pytest.mark.usefixtures("allowed")
def test_the_microsoft_button_comes_before_the_passcode(client: TestClient) -> None:
    page = client.get("/login").text
    assert page.index(BUTTON) < page.index('name="passcode"')
    assert "autofocus" not in page


@pytest.mark.usefixtures("allowed")
def test_the_button_starts_on_the_public_url(client: TestClient) -> None:
    """The azurecontainerapps.io address answers too, but its cookies never reach the callback."""
    host = "https://ca-career-dev.example.uksouth.azurecontainerapps.io"
    page = TestClient(create_app(), base_url=host).get("/login").text
    assert BUTTON in page


def assert_only_the_passcode(client: TestClient) -> None:
    page = client.get("/login").text
    assert "Microsoft" not in page
    assert "autofocus" in page
    client.post("/login", data=login_data(client, "test-passcode"))
    assert client.get("/jobs", follow_redirects=False).status_code == 200


def test_only_the_passcode_shows_until_microsoft_is_set_up(client: TestClient) -> None:
    assert_only_the_passcode(client)


def test_a_deploy_without_a_client_id_is_off_and_not_a_mistake(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """`make deploy` sets the rest whether or not there is a client ID yet."""
    set_up(monkeypatch, MICROSOFT_CLIENT_ID="")
    assert_only_the_passcode(client)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


@pytest.mark.parametrize(
    "broken",
    [
        {"MICROSOFT_CLIENT_ID": "not-a-guid"},
        {"MICROSOFT_TENANT_ID": ""},
        {"MICROSOFT_ALLOWED_OBJECT_IDS": "pat@example.com"},
        {"MICROSOFT_SIGN_IN_KEY": "short"},
        {"APP_URL": "career.example.com"},
        {"APP_URL": "https://career.example.com/a/path"},
        {"APP_URL": ""},
    ],
)
def test_a_broken_set_up_leaves_only_the_passcode_and_warns(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, broken: dict[str, str]
) -> None:
    set_up(monkeypatch, **broken)
    with TestClient(create_app(), base_url="https://testserver") as client:
        assert_only_the_passcode(client)
    assert "microsoft sign-in is off" in caplog.text


@pytest.mark.usefixtures("allowed")
def test_a_wrong_passcode_is_named_and_focus_returns_to_it(client: TestClient) -> None:
    response = client.post("/login", data=login_data(client, "nope"))
    assert response.status_code == 401
    assert "That passcode isn&#39;t right." in response.text
    assert 'role="alert"' in response.text
    assert "autofocus" in response.text


# --- signing in ---------------------------------------------------------------


@pytest.mark.usefixtures("allowed")
def test_someone_on_the_list_lands_on_the_home_page_signed_in(client: TestClient) -> None:
    response = client.get(start(client), follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (303, "/")
    assert client.get("/", follow_redirects=False).status_code == 200


@pytest.mark.usefixtures("allowed")
def test_the_passcode_still_works_beside_microsoft(client: TestClient) -> None:
    client.post("/login", data=login_data(client, "test-passcode"))
    assert client.get("/", follow_redirects=False).status_code == 200


def test_someone_taken_off_the_list_is_signed_out(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_up(monkeypatch)
    client.get(start(client), follow_redirects=False)
    set_up(monkeypatch, MICROSOFT_ALLOWED_OBJECT_IDS=STRANGER)
    assert client.get("/", follow_redirects=False).status_code == 303


def assert_refused(client: TestClient, url: str, message: str) -> None:
    response = client.get(url, follow_redirects=False)
    assert response.status_code == 403
    assert message in response.text
    assert 'role="alert"' in response.text
    assert BUTTON in response.text
    assert client.get("/", follow_redirects=False).status_code == 303


def test_an_account_not_on_the_list_is_told_so(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    set_up(monkeypatch, MICROSOFT_ALLOWED_OBJECT_IDS=STRANGER)
    assert_refused(client, start(client), "That Microsoft account isn&#39;t allowed here.")


@pytest.mark.usefixtures("allowed")
def test_a_cancelled_sign_in_says_so(client: TestClient) -> None:
    cancelled = start(client).replace("code=", "error=access_denied&was=")
    assert_refused(client, cancelled, "Signing in with Microsoft was cancelled.")


@pytest.mark.usefixtures("allowed")
def test_an_expired_sign_in_says_so(client: TestClient) -> None:
    url = start(client)
    client.cookies.clear()
    assert_refused(client, url, "That sign-in expired. Try again.")


@pytest.mark.usefixtures("allowed")
def test_microsoft_being_unreachable_points_to_the_passcode(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreachable(*_args: object, **_kwargs: object) -> None:
        raise URLError("no route")

    monkeypatch.setattr(microsoftsignin, "urlopen", unreachable)
    assert_refused(client, start(client), FAILED)


@pytest.fixture
def hung_endpoint() -> Iterator[tuple[int, list[socket.socket]]]:
    """An identity endpoint that never answers: its port, and the connections it has taken."""
    held: list[socket.socket] = []
    with socket.create_server(("127.0.0.1", 0)) as server:

        def hold() -> None:
            while True:
                try:
                    held.append(server.accept()[0])
                except OSError:
                    return

        thread = threading.Thread(target=hold, daemon=True)
        thread.start()
        yield server.getsockname()[1], held
        server.shutdown(socket.SHUT_RDWR)
        thread.join()
    for connection in held:
        connection.close()


@pytest.mark.usefixtures("allowed")
def test_a_hung_managed_identity_is_a_refusal_within_seconds(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    hung_endpoint: tuple[int, list[socket.socket]],
) -> None:
    port, tries = hung_endpoint
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.setenv("IDENTITY_ENDPOINT", f"http://127.0.0.1:{port}/token")
    monkeypatch.setenv("IDENTITY_HEADER", "header")
    monkeypatch.setenv("AZURE_CLIENT_ID", fake_microsoft.CLIENT)
    monkeypatch.setattr(settings_module, "SIGN_IN_TIMEOUT_SECONDS", 0.5)
    monkeypatch.setattr(deps, "sign_in_credential", settings_module.sign_in_credential)
    fake_microsoft.forget_settings()
    began = time.monotonic()
    assert_refused(client, start(client), FAILED)
    # Counted, as a slow machine stretches the time. The SDK's own timeouts are 300 seconds.
    assert 1 <= len(tries) <= 2
    assert time.monotonic() - began < 20


def test_a_hung_managed_identity_refuses_within_twenty_seconds_when_deployed() -> None:
    # A connection and an answer to wait for, twice.
    assert settings_module.SIGN_IN_TIMEOUT_SECONDS * 4 <= 20


# --- what it must not open or log ---------------------------------------------


@pytest.mark.usefixtures("allowed")
def test_a_microsoft_session_does_not_open_mcp(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MCP_TOKEN", "the-mcp-token")
    fake_microsoft.forget_settings()
    client.get(start(client), follow_redirects=False)
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    session = client.cookies[deps.COOKIE_NAME]
    assert client.post("/mcp", json=body).status_code == 401
    headers = {"Authorization": f"Bearer {session}"}
    assert client.post("/mcp", json=body, headers=headers).status_code == 401


SIGN_IN = {"/login", "/login/microsoft", "/login/microsoft/callback"}


def test_a_signed_out_visitor_is_sent_to_sign_in_from_every_other_route(
    client: TestClient,
) -> None:
    # Whatever is added to the app is either listed here as public or gated.
    direct = {r.path for r in create_app().routes if isinstance(r, Route)}
    own_token = {"/mcp"}
    assert direct <= SIGN_IN | own_token | {
        "/manifest.json",
        "/health",
        "/healthz",
        "/ready",
        "/readyz",
    }
    assert {r.path for r in routes.public.routes} == SIGN_IN | {"/manifest.json"}  # type: ignore[attr-defined]
    gated = [r for r in routes.router.routes if isinstance(r, Route)]
    assert {"/", "/jobs", "/insights", "/profile"} <= {r.path for r in gated}
    for route in gated:
        for method in (route.methods or set()) - {"HEAD"}:
            response = client.request(method, route.path, follow_redirects=False)
            assert (response.status_code, response.headers["location"]) == (303, "/login"), route


@pytest.mark.usefixtures("allowed")
def test_microsofts_code_and_the_person_stay_out_of_the_logs(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    url = start(client)
    client.get(url, follow_redirects=False)
    client.get(url, follow_redirects=False)
    # The test client's own request lines are not the app's.
    ours = " ".join(r.getMessage() for r in caplog.records if not r.name.startswith("http"))
    query = url.partition("?")[2]
    for private in (*(pair.partition("=")[2] for pair in query.split("&")), PERSON):
        assert private not in ours


def test_the_server_writes_no_request_lines(monkeypatch: pytest.MonkeyPatch) -> None:
    """uvicorn's carry the query string, and the callback's holds Microsoft's code."""
    import uvicorn

    from career import cli

    ran: list[dict[str, object]] = []
    monkeypatch.setattr(uvicorn, "run", lambda _app, **options: ran.append(options))
    assert cli.main(["serve"]) == 0
    assert ran[0]["access_log"] is False


TRACED = """
import sys, types
distro = types.ModuleType("azure.monitor.opentelemetry")
distro.configure_azure_monitor = lambda **_: None
sys.modules["azure.monitor.opentelemetry"] = distro

from career import telemetry
assert telemetry.configure("serve")

from fastapi.testclient import TestClient
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from career.api.main import create_app

spans = InMemorySpanExporter()
provider = TracerProvider()
provider.add_span_processor(SimpleSpanProcessor(spans))
app = create_app()
FastAPIInstrumentor.instrument_app(app, tracer_provider=provider)
client = TestClient(app, base_url="https://testserver")
client.get("/login?traced=yes")
client.get("/login/microsoft/callback?code=the-code&state=the-state")
print([dict(span.attributes) for span in spans.get_finished_spans()])
"""


# FastAPI's own tracing, which records requests whenever the instrumentation hasn't wrapped the app.
TRACED_BY_FASTAPI = """
from fastapi.testclient import TestClient
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from career.api.main import app

spans = InMemorySpanExporter()
provider = TracerProvider()
provider.add_span_processor(SimpleSpanProcessor(spans))
trace.set_tracer_provider(provider)
client = TestClient(app, base_url="https://testserver")
client.get("/login?traced=yes")
client.get("/login/microsoft/callback?code=the-code&state=the-state")
print([dict(span.attributes) for span in spans.get_finished_spans()])
"""


@pytest.mark.parametrize("script", [TRACED, TRACED_BY_FASTAPI], ids=["instrumented", "fastapi"])
def test_microsofts_code_stays_out_of_the_traces(script: str) -> None:
    """In its own process: the instrumentation reads what to leave out when it is imported."""
    connection = "InstrumentationKey=00000000-0000-0000-0000-000000000000"
    traced = subprocess.run(
        [sys.executable, "-W", "ignore", "-c", script],
        env={**os.environ, "APPLICATIONINSIGHTS_CONNECTION_STRING": connection},
        capture_output=True,
        text=True,
    )
    assert traced.returncode == 0, traced.stderr
    assert "traced=yes" in traced.stdout
    assert "the-code" not in traced.stdout
    assert "the-state" not in traced.stdout
