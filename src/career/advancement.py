"""Career advancement guidance: the one LLM call, once per pipeline run.

Synthesising "what's missing and what's next" from a handful of aggregated
numbers is a reasoning task a deterministic rule can't do. Cached in the jobs
document, never called per page view.
"""

from __future__ import annotations

import http.client
import json
import logging
import urllib.error
import urllib.request
from dataclasses import replace
from datetime import UTC, datetime

from .model import AdvancementGuidance, MarketInsights, Profile
from .settings import credential, settings

logger = logging.getLogger(__name__)

AI_SCOPE = "https://cognitiveservices.azure.com/.default"
DEPLOYMENT = "guidance"

_STRINGS = {"type": "array", "items": {"type": "string"}}
_PROPERTIES = {
    "skill_gaps": _STRINGS,
    "suggested_next_roles": _STRINGS,
    "rationale": {"type": "string"},
}
RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "advancement_guidance",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": _PROPERTIES,
            "required": list(_PROPERTIES),
            "additionalProperties": False,
        },
    },
}

SYSTEM_PROMPT = (
    "You are a career advisor. Given a person's career profile and a summary "
    "of what the current job market shows for their field, produce a short, "
    "honest gap analysis. Respond with a JSON object with exactly these "
    'keys: "skill_gaps" (a list of up to 5 skills or certifications that '
    "recur in the market signal but are missing from the profile), "
    '"suggested_next_roles" (a list of up to 3 plausible next job titles, '
    'given the profile\'s trajectory), and "rationale" (a short paragraph, '
    "2-4 sentences, explaining the reasoning). Respond with the JSON object "
    "only, no other text."
)

_PROMPT_TEMPLATE = """\
Profile:
- Titles held, newest first: {titles}
- Skills: {skills}
- Certifications: {certifications}

Market signal (from {listing_count} recently fetched job listings):
- Most in-demand of their existing skills: {top_skills}
- Most common job titles seen: {top_titles}
"""


def _build_prompt(profile: Profile, insights: MarketInsights) -> str:
    by_date = sorted(profile.roles, key=lambda role: role.started, reverse=True)
    return _PROMPT_TEMPLATE.format(
        titles=", ".join(replace(profile, roles=tuple(by_date)).all_titles) or "none recorded",
        skills=", ".join(profile.all_skills) or "none recorded",
        certifications=", ".join(c.name for c in profile.certifications) or "none recorded",
        listing_count=insights.listing_count,
        top_skills=", ".join(f"{s} ({n})" for s, n in insights.top_skills) or "not enough data yet",
        top_titles=", ".join(f"{t} ({n})" for t, n in insights.top_titles) or "not enough data yet",
    )


def _prompt_blocked(error: urllib.error.HTTPError) -> bool:
    """Whether this is Azure's content filter refusing the prompt, which it sends as a 400."""
    if error.code != 400:
        return False
    try:
        with error:
            reply = json.loads(error.read())
    except (OSError, http.client.HTTPException, ValueError):
        return False
    match reply:
        case {"error": {"code": "content_filter"}}:
            return True
    return False


def _complete(prompt: str) -> str | None:
    """The model's reply, or None if it is refused, empty or cut off."""
    token = credential().get_token(AI_SCOPE).token
    body = json.dumps(
        {
            "model": DEPLOYMENT,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
            "reasoning_effort": "low",
            # Covers the hidden reasoning as well as the reply.
            "max_completion_tokens": 4000,
            "response_format": RESPONSE_FORMAT,
        }
    ).encode("utf-8")

    # S310: the owner's own setting, not caller-supplied.
    request = urllib.request.Request(  # noqa: S310
        f"{settings().ai_endpoint.rstrip('/')}/openai/v1/chat/completions",
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:  # noqa: S310
            choice = json.loads(response.read().decode("utf-8"))["choices"][0]
    except urllib.error.HTTPError as error:
        if not _prompt_blocked(error):
            raise
        logger.warning("advancement guidance was refused (content_filter on the prompt); skipping")
        return None

    message, finish_reason = choice["message"], choice["finish_reason"]
    if finish_reason != "stop" or message.get("refusal") or not message.get("content"):
        logger.warning(
            "advancement guidance was refused, empty or cut off (finish_reason %s); discarding",
            finish_reason,
        )
        return None
    return str(message["content"])


def _parse(text: str) -> AdvancementGuidance | None:
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = None

    match parsed:
        case {
            "skill_gaps": [*gaps],
            "suggested_next_roles": [*roles],
            "rationale": str(rationale),
        } if all(isinstance(item, str) for item in (*gaps, *roles)):
            return AdvancementGuidance(
                generated_at=datetime.now(UTC),
                skill_gaps=tuple(gaps),
                suggested_next_roles=tuple(roles),
                rationale=rationale,
            )
    logger.warning("advancement guidance was not the expected JSON object; discarding")
    return None


def generate_guidance(profile: Profile, insights: MarketInsights) -> AdvancementGuidance | None:
    """Fresh guidance, or None if the step is skipped or the reply is unusable."""
    if not settings().ai_endpoint:
        logger.info("AI_ENDPOINT not configured; skipping advancement guidance")
        return None

    if settings().azure_keyvault_token:
        logger.info("AZURE_KEYVAULT_TOKEN only opens Key Vault; skipping advancement guidance")
        return None

    if insights.listing_count == 0:
        logger.info("no job listings yet; skipping advancement guidance until there's data")
        return None

    text = _complete(_build_prompt(profile, insights))
    return None if text is None else _parse(text)
