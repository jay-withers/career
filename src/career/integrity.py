"""The rules career's two documents must keep, checked wherever they are written.

`from_json` forgives missing fields, so a parse alone proves little. A problem
names a position or board id, never a company, title or salary: these reach
Log Analytics.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from typing import Any

from .model import CONTRACT_TYPES, WORK_ARRANGEMENTS, JobsDocument, Profile

__all__ = [
    "LISTING_STATUSES",
    "Parsed",
    "check_jobs",
    "check_parsed_profile",
    "check_profile",
    "dump_profile",
    "parse_profile",
]

LISTING_STATUSES = ("new", "reviewed", "dismissed", "applied")

# Stored keys this release migrates rather than keeps, as (object path, key).
MIGRATED = ((("preferences",), "remote_only"),)

Parsed = tuple[Profile, dict[str, Any]]


def parse_profile(raw: bytes) -> Parsed:
    """The profile, and the stored JSON for `dump_profile` to carry from."""
    return Profile.from_json(raw.decode("utf-8")), json.loads(raw)


def dump_profile(parsed: Parsed) -> str:
    """The profile as this release writes it, with the stored `schema_version`
    and any `MIGRATED` keys put back, so the round trip judges the data alone."""
    profile, stored = parsed
    payload = profile.to_dict()
    if "schema_version" in stored:
        payload["schema_version"] = stored["schema_version"]
    for path, key in MIGRATED:
        source: Any = stored
        target: Any = payload
        for part in path:
            source = source.get(part) if isinstance(source, dict) else None
            target = target.get(part) if isinstance(target, dict) else None
        if isinstance(source, dict) and isinstance(target, dict) and key in source:
            target[key] = source[key]
    return json.dumps(payload)


def check_parsed_profile(parsed: Parsed) -> list[str]:
    return check_profile(parsed[0])


def check_profile(profile: Profile) -> list[str]:
    """One line per broken rule; empty when the profile is consistent."""
    problems: list[str] = []
    for i, role in enumerate(profile.roles):
        if role.ended is not None and role.ended < role.started:
            problems.append(f"roles[{i}]: ends before it starts")
    for i, cert in enumerate(profile.certifications):
        if cert.issued is not None and cert.expires is not None and cert.expires < cert.issued:
            problems.append(f"certifications[{i}]: expires before it was issued")

    preferences = profile.preferences
    if preferences.work_arrangement not in WORK_ARRANGEMENTS:
        problems.append("preferences.work_arrangement: not one of " + "/".join(WORK_ARRANGEMENTS))
    if preferences.contract_type not in CONTRACT_TYPES:
        problems.append("preferences.contract_type: not one of " + "/".join(CONTRACT_TYPES))
    for name in ("min_salary", "max_distance_miles"):
        value = getattr(preferences, name)
        if value is not None and not _non_negative(value):
            problems.append(f"preferences.{name}: not a non-negative number")
    return problems


def check_jobs(jobs: JobsDocument) -> list[str]:
    """One line per broken rule in the job cache."""
    problems: list[str] = []
    counts = Counter(listing.key for listing in jobs.listings)
    for (source, external_id), n in sorted(counts.items()):
        if n > 1:
            problems.append(f"listings (source {source}, id {external_id}): stored {n} times")
    for listing in jobs.listings:
        if listing.status not in LISTING_STATUSES:
            problems.append(
                f"listings (source {listing.source}, id {listing.external_id}): "
                "status is not one of " + "/".join(LISTING_STATUSES)
            )
    return problems


def _non_negative(value: Any) -> bool:
    return (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and math.isfinite(value)
        and value >= 0
    )
