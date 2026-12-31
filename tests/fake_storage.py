"""Azure's blob storage, faked where `requests` sends, so the real library runs, retries and all."""

from __future__ import annotations

import io
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from urllib.parse import urlsplit

import pytest
import requests
import urllib3

from career import settings as settings_module
from career import store

HOST = "stcareertest.blob.core.windows.net"
PROFILE, JOBS = "profile/profile.json", "jobs/jobs.json"

# What happens to a request: a response to give instead, an exception, or nothing.
Event = Callable[[requests.PreparedRequest], requests.Response | None]


def _response(
    request: requests.PreparedRequest, status: int, body: bytes = b"", **headers: str
) -> requests.Response:
    headers = {
        "Content-Length": str(len(body)),
        **{k.replace("_", "-"): headers[k] for k in headers},
    }
    response = requests.Response()
    response.request, response.url, response.status_code = request, request.url or "", status
    response.headers.update(headers)
    response.raw = urllib3.HTTPResponse(
        body=io.BytesIO(body), headers=headers, status=status, preload_content=False
    )
    return response


def _error(request: requests.PreparedRequest, status: int, code: str) -> requests.Response:
    body = f"<?xml version='1.0'?><Error><Code>{code}</Code><Message>no</Message></Error>".encode()
    return _response(request, status, body, Content_Type="application/xml", x_ms_error_code=code)


def refuses(status: int, code: str) -> Event:
    return lambda request: _error(request, status, code)


def times_out(_request: requests.PreparedRequest) -> None:
    raise requests.ReadTimeout("no reply")


def cuts_off(request: requests.PreparedRequest) -> requests.Response:
    return _response(
        request, 206, b'{"roles": [', Content_Length="900", Content_Range="bytes 0-899/900"
    )


class Storage:
    """Two containers with one blob each, enforcing `If-Match` as the service does."""

    def __init__(self) -> None:
        self.blobs: dict[str, tuple[bytes, str]] = {}
        self.missing_containers = False
        self.requests: list[tuple[str, str]] = []
        # Tried in order, once each. An `after` event comes when the request has been carried out.
        self.before: list[tuple[str, str, Event]] = []
        self.after: list[tuple[str, str, Event]] = []
        self._writes = 0

    def put(self, blob: str, data: bytes) -> str:
        self._writes += 1
        etag = f'"0x{self._writes}"'
        self.blobs[blob] = (data, etag)
        return etag

    def fail(self, method: str, blob: str, event: Event) -> None:
        """Every try the library makes at one request."""
        self.before += [(method, blob, event)] * 20

    def lose_reply(self, blob: str = PROFILE) -> None:
        """The next write of `blob` lands, but nobody hears."""
        self.after.append(("PUT", blob, times_out))

    def send(
        self, _adapter: object, request: requests.PreparedRequest, **_options: object
    ) -> requests.Response:
        url = urlsplit(request.url or "")
        assert url.hostname == HOST, f"a test reached for {url.hostname}"
        method, blob = request.method or "", url.path.removeprefix("/")
        self.requests.append((method, blob))
        instead = self._happen(self.before, method, blob, request)
        if instead is not None:
            return instead
        response = self._answer(request, method, blob)
        return self._happen(self.after, method, blob, request) or response

    @staticmethod
    def _happen(
        waiting: list[tuple[str, str, Event]],
        method: str,
        blob: str,
        request: requests.PreparedRequest,
    ) -> requests.Response | None:
        for event in waiting:
            if event[:2] == (method, blob):
                waiting.remove(event)
                return event[2](request)
        return None

    def _answer(
        self, request: requests.PreparedRequest, method: str, blob: str
    ) -> requests.Response:
        if self.missing_containers:
            return _error(request, 404, "ContainerNotFound")
        held = self.blobs.get(blob)
        if method == "GET":
            if held is None:
                return _error(request, 404, "BlobNotFound")
            data, etag = held
            span = f"bytes 0-{len(data) - 1}/{len(data)}"
            return _response(request, 206, data, ETag=etag, Content_Range=span)
        assert method == "PUT"
        matches = request.headers.get("If-Match")
        if matches is None:
            assert request.headers["If-None-Match"] == "*", "an unconditional write"
            if held is not None:
                return _error(request, 409, "BlobAlreadyExists")
        elif held is None or held[1] != matches:
            return _error(request, 412, "ConditionNotMet")
        body: Any = request.body
        return _response(
            request, 201, ETag=self.put(blob, body.read() if hasattr(body, "read") else body)
        )


def install(monkeypatch: pytest.MonkeyPatch) -> Storage:
    storage = Storage()
    monkeypatch.setenv("PROFILE_CONTAINER_URL", f"https://{HOST}/profile")
    monkeypatch.setenv("JOBS_CONTAINER_URL", f"https://{HOST}/jobs")
    settings_module.settings.cache_clear()
    token = SimpleNamespace(token="a-token", expires_on=4102444800)
    monkeypatch.setattr(
        store, "credential", lambda: SimpleNamespace(get_token=lambda *_a, **_k: token)
    )
    monkeypatch.setattr(
        requests.adapters.HTTPAdapter,
        "send",
        lambda adapter, request, **options: storage.send(adapter, request, **options),
    )
    # So a retry doesn't wait.
    monkeypatch.setattr("time.sleep", lambda _seconds: None)
    return storage
