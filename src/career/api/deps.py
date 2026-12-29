"""The sign-in gate (appkit): on by default, and a missing passcode fails closed."""

from __future__ import annotations

from appkit.microsoftsignin import ASSERTION_SCOPE, MicrosoftSignIn
from appkit.passcode import PasscodeGate

from ..settings import Settings, optional_secret, secret, settings, sign_in_credential

COOKIE_NAME = "career_session"


def _microsoft_settings() -> Settings:
    """None of them without a client ID: `make deploy` sets the rest even while this is off."""
    cfg = settings()
    if cfg.microsoft_client_id.strip():
        return cfg
    return cfg.model_copy(update={"microsoft_tenant_id": "", "microsoft_allowed_object_ids": ""})


gate = PasscodeGate(COOKIE_NAME, settings=settings, secret=secret)
microsoft = MicrosoftSignIn(
    gate,
    settings=_microsoft_settings,
    signing_key=lambda: optional_secret("MICROSOFT-SIGN-IN-KEY"),
    base_url=lambda: settings().app_url,
    assertion=lambda: sign_in_credential().get_token(ASSERTION_SCOPE).token,
)

issue = gate.issue
valid = gate.valid
check_passcode = gate.check_passcode
require_session = gate.require_session
