"""The shape every job-board adapter returns."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

from ..model import JobListing


def listing(
    *,
    source: str,
    external_id: str,
    title: str,
    company: str,
    location: str,
    url: str,
    description: str,
    posted_date: date | None,
    raw_payload: dict[str, Any],
    salary_min: float | None = None,
    salary_max: float | None = None,
) -> JobListing:
    """Build a `JobListing` with `fetched_at` stamped now, in UTC; salary defaults to not stated.

    A board can send null for any text.
    """
    return JobListing(
        source=source,
        external_id=external_id,
        title=title or "",
        company=company or "",
        location=location or "",
        url=url or "",
        description=description or "",
        posted_date=posted_date,
        fetched_at=datetime.now(UTC),
        raw_payload=raw_payload,
        salary_min=salary_min,
        salary_max=salary_max,
    )
