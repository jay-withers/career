"""Configuration and secret resolution.

Secrets come from the environment, then `.env`, then Key Vault, so `make run`
needs no Azure. `secret("APP-PASSCODE")` reads `$APP_PASSCODE` first.
"""

from __future__ import annotations

import os
import re
from functools import cache, lru_cache
from typing import Any

from appkit import keyvault

# Re-exported: the tests (and conftest's cache clearing) reach them here.
from appkit.keyvault import KEY_VAULT_SCOPE as KEY_VAULT_SCOPE
from appkit.keyvault import StaticTokenCredential as StaticTokenCredential
from appkit.keyvault import dotenv as dotenv
from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# To connect, then again to be answered, for each of two tries.
SIGN_IN_TIMEOUT_SECONDS = 5.0


class Settings(BaseSettings):
    """Non-secret configuration, safe in a log line but for `microsoft_allowed_object_ids`."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    environment: str = "dev"

    key_vault_uri: str = ""
    # Empty locally, which falls back to DefaultAzureCredential.
    azure_client_id: str = ""
    azure_keyvault_token: str = ""

    applicationinsights_connection_string: str = ""

    # Empty means a local file instead (see store.py).
    profile_container_url: str = ""
    jobs_container_url: str = ""

    # The Azure OpenAI account. Empty skips the advancement guidance.
    ai_endpoint: str = ""

    local_profile_path: str = ".career-profile.json"
    local_jobs_path: str = ".career-jobs.json"

    # On by default, so forgetting to configure it fails closed.
    require_passcode: bool = True

    # Absent means a key derived from the passcode: a per-process key would log
    # the browser out on every scale-from-zero.
    cookie_secret: str = ""

    # Thirty days: a login every visit to a personal tool buys nothing.
    cookie_max_age_seconds: int = 60 * 60 * 24 * 30

    # Google covers Reed's adverts too, so Reed is off unless "google,reed".
    job_sources: str = "google"

    # Out of SerpApi's free 250 a month, leaving a margin for "refresh now".
    google_jobs_monthly_searches: int = 200
    # So the month's first runs can't spend what its last ones need.
    google_jobs_searches_per_run: int = 20

    # The sender must be on a domain verified in Resend; the recipient is a secret.
    digest_from: str = "career <digest@career.jaywithers.uk>"
    # Also where Microsoft sends people back to. Anything but an origin counts as empty, which
    # hides that button rather than stopping the passcode too.
    app_url: str = "https://career.jaywithers.uk"

    # Sign in with Microsoft; an empty client ID turns it off. The object IDs, separated by
    # commas, are who may use it.
    microsoft_client_id: str = ""
    microsoft_tenant_id: str = ""
    microsoft_allowed_object_ids: str = Field(default="", repr=False)

    # The owner's age public key; its private half stays offline.
    backup_bucket: str = ""
    backup_r2_endpoint: str = ""
    backup_age_recipient: str = ""

    log_level: str = Field(default="INFO")

    @field_validator("app_url")
    @classmethod
    def _origin(cls, value: str) -> str:
        found = re.fullmatch(r"(https?://[\w.-]+(?::\d+)?)/?", value.strip())
        return found.group(1) if found else ""


@lru_cache(maxsize=1)
def settings() -> Settings:
    return Settings()


def on_container_app() -> bool:
    """Whether this is an app or a job on Container Apps, which sets one of these in each."""
    return bool(os.environ.get("CONTAINER_APP_NAME") or os.environ.get("CONTAINER_APP_JOB_NAME"))


@cache
def secret(name: str) -> str:
    """Resolve a secret by its hyphenated Key Vault name, raising if it is absent."""
    return keyvault.resolve(name, key_vault_uri=settings().key_vault_uri, credential=credential)


@cache
def optional_secret(name: str) -> str | None:
    """Resolve a secret that may not exist, or None. Auth and network errors still raise."""
    return keyvault.resolve_optional(
        name, key_vault_uri=settings().key_vault_uri, credential=credential
    )


@lru_cache(maxsize=1)
def credential() -> Any:
    """The credential for Key Vault, Blob Storage and the model."""
    cfg = settings()
    return keyvault.make_credential(
        keyvault_token=cfg.azure_keyvault_token, client_id=cfg.azure_client_id
    )


@lru_cache(maxsize=1)
def sign_in_credential() -> Any:
    """The app's identity, for Microsoft sign-in. Apart from `credential`, whose five-minute
    timeouts would leave someone waiting on a hung identity endpoint."""
    from azure.identity import ManagedIdentityCredential

    return ManagedIdentityCredential(
        client_id=settings().azure_client_id or None,
        connection_timeout=SIGN_IN_TIMEOUT_SECONDS,
        read_timeout=SIGN_IN_TIMEOUT_SECONDS,
        retry_total=1,
    )
