"""Microsoft sign-in seen from outside: who gets in, for how long, and what gives nobody away."""

from __future__ import annotations

import base64
import gzip
import io
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, ClassVar

import httpx2
import pytest
from appkit import microsoftsignin, passcode, testing
from fastapi.testclient import TestClient

from career.api import deps
from career.api.main import create_app

from .fake_microsoft import (
    ENV,
    PERSON,
    STRANGER,
    TENANT,
    approve,
    forget_settings,
    set_up,
    start,
    urlopen,
)
from .test_api import login_data
from .test_mcp import HEADERS, INITIALIZE, TOKEN

MONTH = 60 * 60 * 24 * 30
FAILED = "Signing in with Microsoft didn&#39;t work"
NOT_ALLOWED = "That Microsoft account isn&#39;t allowed here."


def browser() -> TestClient:
    """A fresh app and a fresh browser, as after a restart."""
    return TestClient(create_app(), base_url="https://testserver")


def is_in(client: TestClient) -> bool:
    return client.get("/jobs", follow_redirects=False).status_code == 200


def by_microsoft() -> TestClient:
    client = browser()
    response = client.get(start(client), follow_redirects=False)
    assert response.status_code == 303, response.text
    return client


def by_passcode() -> TestClient:
    client = browser()
    response = client.post(
        "/login", data=login_data(client, "test-passcode"), follow_redirects=False
    )
    assert response.status_code == 303, response.text
    return client


def restarted(client: TestClient) -> TestClient:
    """The same browser, met by an app that has just started."""
    forget_settings()
    again = browser()
    again.cookies.set(deps.COOKIE_NAME, client.cookies[deps.COOKIE_NAME])
    return again


def answer_with(monkeypatch: pytest.MonkeyPatch, **changes: object) -> None:
    """Change the ID token's claims; None leaves one out."""

    def changed(request: Any, timeout: float) -> io.BytesIO:
        token = json.load(urlopen(request, timeout))["id_token"].split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))) | changes
        claims = {name: value for name, value in claims.items() if value is not None}
        body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
        return io.BytesIO(json.dumps({"id_token": f"header.{body}.signature"}).encode())

    monkeypatch.setattr(microsoftsignin, "urlopen", changed)


# --- how long it lasts ----------------------------------------------------------


def test_both_ways_in_set_the_same_cookie_but_for_its_value(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_up(monkeypatch)

    def session(response: Any) -> dict[str, object]:
        for header in response.headers.get_list("set-cookie"):
            if header.startswith(f"{deps.COOKIE_NAME}="):
                return dict(SimpleCookie(header)[deps.COOKIE_NAME].items())
        raise AssertionError("no session")

    client = browser()
    microsoft = session(client.get(start(client), follow_redirects=False))
    client = browser()
    data = login_data(client, "test-passcode")
    assert microsoft == session(client.post("/login", data=data, follow_redirects=False))
    assert microsoft["max-age"] == str(MONTH)


@pytest.mark.parametrize("sign_in", [by_microsoft, by_passcode])
def test_a_session_lasts_thirty_days_and_no_longer(
    monkeypatch: pytest.MonkeyPatch, sign_in: Callable[[], TestClient]
) -> None:
    set_up(monkeypatch)
    now = time.time()
    token = sign_in().cookies[deps.COOKIE_NAME]
    for later, expected in ((MONTH - 60, True), (MONTH + 60, False)):
        monkeypatch.setattr(passcode.time, "time", lambda at=now + later: at)
        assert deps.valid(token) is expected


# --- who gets in ----------------------------------------------------------------


@pytest.mark.parametrize(
    "listed", [PERSON.upper(), f" {STRANGER} , {PERSON} ", f"{PERSON},{PERSON},"]
)
def test_the_list_is_forgiving_about_case_spaces_and_repeats(
    monkeypatch: pytest.MonkeyPatch, listed: str
) -> None:
    set_up(monkeypatch, MICROSOFT_ALLOWED_OBJECT_IDS=listed)
    assert is_in(by_microsoft())


@pytest.mark.parametrize(
    "claims",
    [
        # Every other claim says it is them; only the object ID counts.
        dict.fromkeys(("email", "preferred_username", "upn", "sub", "name"), PERSON)
        | {"oid": STRANGER},
        {"oid": None, "sub": PERSON, "email": PERSON},
        {"oid": ""},
        {"oid": [PERSON]},
    ],
)
def test_only_the_object_id_says_who_someone_is(
    monkeypatch: pytest.MonkeyPatch, claims: dict[str, object]
) -> None:
    set_up(monkeypatch)
    answer_with(monkeypatch, **claims)
    client = browser()
    response = client.get(start(client), follow_redirects=False)
    assert response.status_code == 403
    assert NOT_ALLOWED in response.text
    assert not is_in(client)


@pytest.mark.parametrize(
    "claims",
    [
        {"tid": STRANGER},
        {"iss": f"https://login.microsoftonline.com/{STRANGER}/v2.0"},
        {"tid": None},
        {"aud": STRANGER},
        {"nonce": "another"},
        {"nonce": None},
        {"exp": 1},
    ],
)
def test_a_listed_object_id_in_someone_elses_token_is_refused(
    monkeypatch: pytest.MonkeyPatch, claims: dict[str, object]
) -> None:
    set_up(monkeypatch)
    answer_with(monkeypatch, **claims)
    client = browser()
    response = client.get(start(client), follow_redirects=False)
    assert response.status_code == 403
    assert FAILED in response.text
    assert not is_in(client)


def test_people_are_asked_for_in_the_one_tenant(monkeypatch: pytest.MonkeyPatch) -> None:
    set_up(monkeypatch)
    location = browser().get("/login/microsoft", follow_redirects=False).headers["location"]
    assert location.startswith(f"https://login.microsoftonline.com/{TENANT}/")


# --- losing access --------------------------------------------------------------


def test_removing_one_person_leaves_everyone_else_signed_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_up(monkeypatch, MICROSOFT_ALLOWED_OBJECT_IDS=f"{PERSON},{STRANGER}")
    removed, passcode_user = by_microsoft(), by_passcode()
    answer_with(monkeypatch, oid=STRANGER)
    kept = by_microsoft()
    monkeypatch.setenv("MICROSOFT_ALLOWED_OBJECT_IDS", STRANGER)
    assert [is_in(restarted(c)) for c in (removed, kept, passcode_user)] == [False, True, True]


@pytest.mark.parametrize(
    "change",
    [
        {"MICROSOFT_CLIENT_ID": ""},
        {"MICROSOFT_SIGN_IN_KEY": "another-signing-key-for-tests-0123456789"},
    ],
)
def test_turning_it_off_or_changing_the_key_ends_only_microsofts_sessions(
    monkeypatch: pytest.MonkeyPatch, change: dict[str, str]
) -> None:
    set_up(monkeypatch)
    microsoft, passcode_user = by_microsoft(), by_passcode()
    assert is_in(restarted(microsoft))
    for name, value in change.items():
        monkeypatch.setenv(name, value)
    assert not is_in(restarted(microsoft))
    assert is_in(restarted(passcode_user))


def test_one_kind_of_session_cannot_be_made_into_the_other(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_up(monkeypatch)
    named = by_microsoft().cookies[deps.COOKIE_NAME]
    plain = by_passcode().cookies[deps.COOKIE_NAME]
    assert PERSON not in named
    for forged in (f"person.{plain}", named.removeprefix("person."), "person..", "person.1.é"):
        assert not deps.valid(forged), forged


# --- the passcode whatever Microsoft is doing -------------------------------------


def test_the_passcode_works_while_the_signing_key_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_up(monkeypatch)

    def unreadable(_name: str) -> str:
        raise RuntimeError("the vault is away")

    monkeypatch.setattr(deps, "optional_secret", unreadable)
    client = browser()
    assert "Microsoft" not in client.get("/login").text
    assert is_in(by_passcode())


def test_the_passcode_works_from_the_page_a_failed_sign_in_leaves(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_up(monkeypatch, MICROSOFT_ALLOWED_OBJECT_IDS=STRANGER)
    client = browser()
    assert client.get(start(client), follow_redirects=False).status_code == 403
    client.post("/login", data=login_data(client, "test-passcode"))
    assert is_in(client)


def test_a_refusal_does_not_end_the_session_someone_already_has(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_up(monkeypatch, MICROSOFT_ALLOWED_OBJECT_IDS=STRANGER)
    client = by_passcode()
    assert client.get(start(client), follow_redirects=False).status_code == 403
    assert is_in(client)


# --- the addresses opened by hand -------------------------------------------------


def test_microsofts_addresses_lead_to_the_passcode_when_it_is_not_set_up() -> None:
    client = browser()
    response = client.get("/login/microsoft", follow_redirects=False)
    assert (response.status_code, response.headers["location"]) == (303, "/login")
    response = client.get("/login/microsoft/callback?code=a&state=b", follow_redirects=False)
    assert response.status_code == 403
    assert 'href="' + "https://testserver" not in response.text
    assert 'name="passcode"' in response.text


@pytest.mark.parametrize(
    "query",
    [
        "",
        "code=a",
        "state=b",
        "code=a&state=b",
        "code=%ff%00&state=%f0%9f%94%91",
        "error=%3Cscript%3Ealert(1)%3C/script%3E&error_description=%3Cscript%3E",
    ],
)
def test_a_callback_nobody_started_is_a_refusal(
    monkeypatch: pytest.MonkeyPatch, query: str
) -> None:
    set_up(monkeypatch)
    client = browser()
    client.get("/login/microsoft", follow_redirects=False)
    response = client.get(f"/login/microsoft/callback?{query}", follow_redirects=False)
    assert response.status_code == 403
    assert "<script" not in response.text
    assert not is_in(client)


def test_a_sign_in_works_once_and_only_in_the_browser_that_began_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_up(monkeypatch)
    began, other = browser(), browser()
    other.get("/login/microsoft", follow_redirects=False)
    url = start(began)
    assert other.get(url, follow_redirects=False).status_code == 403
    assert not is_in(other)
    assert began.get(url, follow_redirects=False).status_code == 303
    assert began.get(url, follow_redirects=False).status_code == 403


def test_the_callback_goes_home_whatever_the_address_asks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    set_up(monkeypatch)
    client = browser()
    url = f"{start(client)}&to=https://evil.example&next=//evil.example"
    assert client.get(url, follow_redirects=False).headers["location"] == "/"


# --- /mcp -----------------------------------------------------------------------


@pytest.mark.parametrize("changes", [{}, {"MICROSOFT_SIGN_IN_KEY": "short"}])
def test_the_connectors_token_works_as_before(
    monkeypatch: pytest.MonkeyPatch, changes: dict[str, str]
) -> None:
    monkeypatch.setenv("MCP_TOKEN", TOKEN)
    set_up(monkeypatch, **changes)
    body = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": INITIALIZE}
    with browser() as client:
        assert client.post("/mcp", json=body, headers=HEADERS).status_code == 200
        client.headers["Authorization"] = f"Bearer {TOKEN}"
        assert not is_in(client)


# --- what is written down ---------------------------------------------------------

# `career serve` as deployed, but for the two calls that would leave this machine. Nothing here
# imports FastAPI first, as that decides which tracing the app gets.
SERVE = """
import sys, urllib.request
import azure.identity

real = urllib.request.urlopen

def urlopen(request, *args, **kwargs):
    if "login.microsoftonline.com" not in getattr(request, "full_url", ""):
        return real(request, *args, **kwargs)
    from tests import fake_microsoft
    return fake_microsoft.urlopen(request, 1)

class Identity:
    def __init__(self, **_):
        pass

    def get_token(self, scope):
        from tests import fake_microsoft
        return fake_microsoft.Identity().get_token(scope)

urllib.request.urlopen = urlopen
azure.identity.ManagedIdentityCredential = Identity

from career.cli import main
sys.exit(main(["serve", "--host", "127.0.0.1", "--port", sys.argv[1]]))
"""


class Ingestion(BaseHTTPRequestHandler):
    """Application Insights: keeps what it is sent, unzipped."""

    received: ClassVar[list[str]] = []

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["Content-Length"]))
        if self.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        self.received.append(body.decode())
        answer = b'{"itemsReceived": 1, "itemsAccepted": 1, "errors": []}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    def log_message(self, *_args: object) -> None:
        pass


@pytest.fixture
def ingestion(monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    monkeypatch.setattr(Ingestion, "received", [])
    server = ThreadingHTTPServer(("127.0.0.1", 0), Ingestion)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/"
    server.shutdown()
    server.server_close()
    thread.join()


def test_nothing_private_is_printed_or_sent_to_application_insights(
    ingestion: str, tmp_path: Path
) -> None:
    """The real server and Azure's own exporter: a sign-in, a replay and a refusal."""
    port = testing.free_port()
    printed = tmp_path / "printed"
    origin = f"http://127.0.0.1:{port}"
    env = {
        **os.environ,
        **ENV,
        "APP_URL": origin,
        "PYTHONUNBUFFERED": "1",
        "NO_PROXY": "127.0.0.1",
        "no_proxy": "127.0.0.1",
        "APPLICATIONINSIGHTS_CONNECTION_STRING": (
            "InstrumentationKey=00000000-0000-0000-0000-000000000000;"
            f"IngestionEndpoint={ingestion};LiveEndpoint={ingestion}"
        ),
        # Neither usage statistics nor remote settings, which would go to Azure itself.
        "APPLICATIONINSIGHTS_STATSBEAT_DISABLED_ALL": "true",
        "APPLICATIONINSIGHTS_CONTROLPLANE_DISABLED": "true",
        "OTEL_EXPERIMENTAL_RESOURCE_DETECTORS": "otel",
        # Every request, or the default's few a second could leave out the one that matters.
        "OTEL_TRACES_SAMPLER": "microsoft.fixed_percentage",
        "OTEL_TRACES_SAMPLER_ARG": "1.0",
    }
    with printed.open("w") as out:
        server = subprocess.Popen(
            [sys.executable, "-W", "ignore", "-c", SERVE, str(port)],
            env=env,
            cwd=Path(__file__).parents[1],
            stdout=out,
            stderr=subprocess.STDOUT,
        )
        try:
            with httpx2.Client(base_url=origin, trust_env=False, timeout=30) as client:
                for _ in range(300):
                    try:
                        client.get("/healthz")
                        break
                    except httpx2.TransportError:
                        time.sleep(0.2)
                client.get("/login?traced=yes")
                began = client.get("/login/microsoft")
                flow = began.headers["set-cookie"].partition(";")[0]
                url = approve(began.headers["location"])
                signed_in = client.get(url, headers={"Cookie": flow})
                assert signed_in.status_code == 303, printed.read_text()
                session = signed_in.headers["set-cookie"].partition(";")[0]
                assert client.get("/jobs", headers={"Cookie": session}).status_code == 200
                assert client.get(url).status_code == 403
        finally:
            server.terminate()
            server.wait(timeout=30)
    output, sent = printed.read_text(), "\n".join(Ingestion.received)
    assert "Uvicorn running" in output
    assert "traced=yes" in sent and "/jobs" in sent
    private = {PERSON, ENV["MICROSOFT_SIGN_IN_KEY"], "the-assertion", "test-passcode"}
    private |= {pair.partition("=")[2] for pair in url.partition("?")[2].split("&")}
    private |= {cookie.partition("=")[2] for cookie in (flow, session)}
    for value in private:
        assert value not in output
        assert value not in sent
