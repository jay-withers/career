"""Fixtures shared by the suite; `fake_secrets` keeps every test off real Azure."""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from career import settings as settings_module
from career.api import deps

from . import fake_microsoft


@pytest.fixture(autouse=True)
def fake_secrets(monkeypatch: pytest.MonkeyPatch, tmp_path) -> Iterator[None]:
    """Resolve every secret from the environment, never from Azure."""
    monkeypatch.setenv("APP_PASSCODE", "test-passcode")
    monkeypatch.delenv("KEY_VAULT_URI", raising=False)
    monkeypatch.delenv("PROFILE_CONTAINER_URL", raising=False)
    monkeypatch.delenv("JOBS_CONTAINER_URL", raising=False)
    monkeypatch.delenv("AZURE_CLIENT_ID", raising=False)
    monkeypatch.delenv("REED_API_KEY", raising=False)
    monkeypatch.delenv("SERPAPI_API_KEY", raising=False)
    monkeypatch.delenv("JOB_SOURCES", raising=False)
    monkeypatch.delenv("GOOGLE_JOBS_MONTHLY_SEARCHES", raising=False)
    monkeypatch.delenv("GOOGLE_JOBS_SEARCHES_PER_RUN", raising=False)
    # Empty, not removed, or Settings would read a developer's `.env`.
    monkeypatch.setenv("AI_ENDPOINT", "")
    monkeypatch.delenv("MCP_TOKEN", raising=False)
    for name in ("SENTRY_DSN", "CONTAINER_APP_NAME", "CONTAINER_APP_JOB_NAME"):
        monkeypatch.delenv(name, raising=False)
    for name in ("APP_URL", *fake_microsoft.ENV):
        monkeypatch.delenv(name, raising=False)
    # A failed read of the signing key is remembered for a minute, across tests.
    monkeypatch.setattr(deps.microsoft, "_retry_at", 0.0)
    # Or a developer's own setting would ship spans from the suite.
    monkeypatch.delenv("APPLICATIONINSIGHTS_CONNECTION_STRING", raising=False)
    monkeypatch.setenv("LOCAL_PROFILE_PATH", str(tmp_path / "profile.json"))
    monkeypatch.setenv("LOCAL_JOBS_PATH", str(tmp_path / "jobs.json"))

    _clear()
    yield
    _clear()


def _clear() -> None:
    settings_module.settings.cache_clear()
    settings_module.secret.cache_clear()
    settings_module.optional_secret.cache_clear()
    settings_module.dotenv.cache_clear()
    settings_module.credential.cache_clear()
    settings_module.sign_in_credential.cache_clear()
