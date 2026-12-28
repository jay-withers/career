from __future__ import annotations

import io
import json
import logging
import urllib.error
import urllib.request
from datetime import UTC, date, datetime
from email.message import Message
from types import SimpleNamespace
from typing import Any

import pytest

from career import advancement
from career.advancement import SYSTEM_PROMPT, _build_prompt, generate_guidance
from career.model import MarketInsights, Profile, Role
from career.settings import settings

PROFILE = Profile(extra_skills=("zz-private-skill",))
GUIDANCE = {
    "skill_gaps": ["Kubernetes"],
    "suggested_next_roles": ["Staff Engineer"],
    "rationale": "Because reasons.",
}


def _insights(listing_count: int = 5) -> MarketInsights:
    return MarketInsights(
        generated_at=datetime(2024, 1, 1, tzinfo=UTC), listing_count=listing_count
    )


class FakeModel:
    """Stands in for the identity and for Azure OpenAI, recording what each was asked."""

    def __init__(self) -> None:
        self.scopes: list[str] = []
        self.requests: list[urllib.request.Request] = []
        self.finish_reason = "stop"
        self.message: dict[str, Any] = {"content": json.dumps(GUIDANCE), "refusal": None}
        self.http_error: tuple[int, bytes] | None = None

    def get_token(self, *scopes: str) -> SimpleNamespace:
        self.scopes.extend(scopes)
        return SimpleNamespace(token="an-entra-token")

    def urlopen(self, request: urllib.request.Request, **_kwargs: object) -> FakeModel:
        self.requests.append(request)
        if self.http_error is not None:
            code, body = self.http_error
            raise urllib.error.HTTPError(
                request.full_url, code, "error", Message(), io.BytesIO(body)
            )
        return self

    def __enter__(self) -> FakeModel:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def read(self) -> bytes:
        choice = {"finish_reason": self.finish_reason, "message": self.message}
        return json.dumps({"choices": [choice]}).encode("utf-8")


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> FakeModel:
    fake = FakeModel()
    monkeypatch.setenv("AI_ENDPOINT", "https://oai-test.openai.azure.com/")
    monkeypatch.setenv("AZURE_KEYVAULT_TOKEN", "")
    monkeypatch.setattr(advancement, "credential", lambda: fake)
    monkeypatch.setattr(urllib.request, "urlopen", fake.urlopen)
    return fake


def test_guidance_is_one_call_to_the_deployment_as_the_apps_identity(model: FakeModel) -> None:
    guidance = generate_guidance(PROFILE, _insights())

    assert guidance is not None
    assert guidance.skill_gaps == ("Kubernetes",)
    assert guidance.suggested_next_roles == ("Staff Engineer",)
    assert guidance.rationale == "Because reasons."

    (request,) = model.requests
    assert request.get_method() == "POST"
    assert request.full_url == "https://oai-test.openai.azure.com/openai/v1/chat/completions"
    assert model.scopes == ["https://cognitiveservices.azure.com/.default"]
    assert request.headers == {
        "Content-type": "application/json",
        "Authorization": "Bearer an-entra-token",
    }


def test_the_request_asks_for_exactly_the_guidance_fields(model: FakeModel) -> None:
    generate_guidance(PROFILE, _insights())

    (request,) = model.requests
    assert isinstance(request.data, bytes)
    body = json.loads(request.data)
    response_format = body.pop("response_format")
    assert body == {
        "model": "guidance",
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": _build_prompt(PROFILE, _insights())},
        ],
        "reasoning_effort": "low",
        "max_completion_tokens": 4000,
    }
    assert response_format["type"] == "json_schema"
    assert response_format["json_schema"]["strict"] is True
    assert response_format["json_schema"]["name"]
    schema = response_format["json_schema"]["schema"]
    strings = {"type": "array", "items": {"type": "string"}}
    assert schema["type"] == "object"
    assert schema["properties"] == {
        "skill_gaps": strings,
        "suggested_next_roles": strings,
        "rationale": {"type": "string"},
    }
    assert sorted(schema["required"]) == sorted(GUIDANCE)
    assert schema["additionalProperties"] is False


@pytest.mark.parametrize(
    ("endpoint", "listing_count"), [("", 5), ("https://oai-test.openai.azure.com/", 0)]
)
def test_guidance_is_skipped_without_an_endpoint_or_listings(
    model: FakeModel,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    endpoint: str,
    listing_count: int,
) -> None:
    monkeypatch.setenv("AI_ENDPOINT", endpoint)

    with caplog.at_level(logging.INFO):
        assert generate_guidance(PROFILE, _insights(listing_count)) is None

    assert [record.levelname for record in caplog.records] == ["INFO"]
    assert "skipping advancement guidance" in caplog.text
    assert (model.scopes, model.requests) == ([], [])


def test_a_key_vault_only_token_is_never_sent_to_the_model(
    model: FakeModel, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("AZURE_KEYVAULT_TOKEN", "a-vault-token")

    with caplog.at_level(logging.INFO):
        assert generate_guidance(PROFILE, _insights()) is None

    assert "AZURE_KEYVAULT_TOKEN" in caplog.text
    assert "a-vault-token" not in caplog.text
    assert (model.scopes, model.requests) == ([], [])


@pytest.mark.parametrize(
    ("finish_reason", "message"),
    [
        ("length", {"content": json.dumps(GUIDANCE)}),
        ("content_filter", {"content": json.dumps(GUIDANCE)}),
        ("stop", {"content": None, "refusal": "zz-reply"}),
        ("stop", {"content": None}),
        ("stop", {"content": ""}),
        ("stop", {"content": "zz-reply, not json"}),
        ("stop", {"content": '["zz-reply"]'}),
        ("stop", {"content": '{"rationale": "zz-reply"}'}),
        ("stop", {"content": json.dumps({**GUIDANCE, "skill_gaps": "zz-reply"})}),
        ("stop", {"content": json.dumps({**GUIDANCE, "suggested_next_roles": [1]})}),
        ("stop", {"content": json.dumps({**GUIDANCE, "rationale": None})}),
    ],
)
def test_an_unusable_reply_is_discarded_with_a_warning_that_does_not_quote_it(
    model: FakeModel,
    caplog: pytest.LogCaptureFixture,
    finish_reason: str,
    message: dict[str, Any],
) -> None:
    model.finish_reason, model.message = finish_reason, message

    with caplog.at_level(logging.DEBUG):
        assert generate_guidance(PROFILE, _insights()) is None

    assert [record.levelname for record in caplog.records] == ["WARNING"]
    for private in ("zz-reply", "zz-private-skill", "Kubernetes", "an-entra-token"):
        assert private not in caplog.text


def _error_body(code: str) -> bytes:
    return json.dumps({"error": {"code": code, "message": "zz-reply"}}).encode("utf-8")


def test_a_prompt_azure_blocks_is_discarded_with_a_warning_that_does_not_quote_it(
    model: FakeModel, caplog: pytest.LogCaptureFixture
) -> None:
    model.http_error = (400, _error_body("content_filter"))

    with caplog.at_level(logging.DEBUG):
        assert generate_guidance(PROFILE, _insights()) is None

    assert [record.levelname for record in caplog.records] == ["WARNING"]
    for private in ("zz-reply", "zz-private-skill", "an-entra-token"):
        assert private not in caplog.text


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (400, _error_body("invalid_request_error")),
        (400, b"zz-reply, not json"),
        (400, b"\xff"),
        (400, b'["zz-reply"]'),
        (400, b'{"error": "content_filter"}'),
        (429, _error_body("content_filter")),
        (500, b""),
    ],
)
def test_any_other_http_error_is_raised(
    model: FakeModel, caplog: pytest.LogCaptureFixture, status: int, body: bytes
) -> None:
    model.http_error = (status, body)

    with caplog.at_level(logging.DEBUG), pytest.raises(urllib.error.HTTPError) as raised:
        generate_guidance(PROFILE, _insights())

    raised.value.close()
    assert raised.value.code == status
    assert caplog.records == []


def test_the_suite_leaves_the_model_unconfigured() -> None:
    assert settings().ai_endpoint == ""


def test_the_prompt_lists_titles_by_date_not_in_the_order_they_were_added() -> None:
    held = {"Lead": 2022, "Junior": 2012, "Engineer": 2016}
    roles = tuple(Role("Acme", title, date(year, 1, 1)) for title, year in held.items())
    insights = MarketInsights(generated_at=datetime(2024, 1, 1, tzinfo=UTC), listing_count=5)

    assert "newest first: Lead, Engineer, Junior\n" in _build_prompt(Profile(roles=roles), insights)
