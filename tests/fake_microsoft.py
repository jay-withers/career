"""A stand-in for Microsoft's sign-in and the managed identity: no test reaches either."""

from __future__ import annotations

import base64
import io
import json
import time
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

import pytest
from appkit import microsoftsignin
from fastapi.testclient import TestClient

from career import settings as settings_module
from career.api import deps

TENANT = "11111111-aaaa-4aaa-8aaa-111111111111"
CLIENT = "22222222-bbbb-4bbb-8bbb-222222222222"
PERSON = "33333333-cccc-4ccc-8ccc-333333333333"
STRANGER = "44444444-dddd-4ddd-8ddd-444444444444"
APP_URL = "https://testserver"
ENV = {
    "MICROSOFT_TENANT_ID": TENANT,
    "MICROSOFT_CLIENT_ID": CLIENT,
    "MICROSOFT_ALLOWED_OBJECT_IDS": PERSON,
    "MICROSOFT_SIGN_IN_KEY": "a-signing-key-for-tests-only-0123456789",
}


def set_up(monkeypatch: pytest.MonkeyPatch, **changes: str) -> None:
    for name, value in ({"APP_URL": APP_URL} | ENV | changes).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(microsoftsignin, "urlopen", urlopen)
    monkeypatch.setattr(deps, "sign_in_credential", Identity)
    forget_settings()


def forget_settings() -> None:
    settings_module.settings.cache_clear()
    settings_module.optional_secret.cache_clear()


class Identity:
    """The managed identity, which only vouches for the app to Entra."""

    def get_token(self, scope: str) -> SimpleNamespace:
        assert scope == "api://AzureADTokenExchange/.default"
        return SimpleNamespace(token="the-assertion")


def start(client: TestClient) -> str:
    """Follow the button to Microsoft, returning where it sends the browser back to."""
    response = client.get("/login/microsoft", follow_redirects=False)
    assert response.status_code == 303
    return approve(response.headers["location"])


def approve(location: str) -> str:
    """Where Microsoft sends the browser back to. The code carries the nonce to `urlopen`."""
    asked = dict(parse_qsl(urlsplit(location).query))
    return f"{asked['redirect_uri']}?{urlencode({'state': asked['state'], 'code': asked['nonce']})}"


def urlopen(request: Any, timeout: float) -> io.BytesIO:
    """The token endpoint's answer: an ID token for PERSON."""
    form = dict(parse_qsl(request.data.decode()))
    assert form["client_assertion"] == "the-assertion"
    claims = {
        "iss": f"https://login.microsoftonline.com/{TENANT}/v2.0",
        "tid": TENANT,
        "aud": form["client_id"],
        "exp": int(time.time()) + 3600,
        "nonce": form["code"],
        "oid": PERSON,
    }
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).decode()
    return io.BytesIO(json.dumps({"id_token": f"header.{body}.signature"}).encode())
