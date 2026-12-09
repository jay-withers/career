"""Market insights: how often the profile's own skills and each title appear in listings.

`listing_count` is carried so the UI can caveat a small sample.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime

from .matching import skill_matcher
from .model import JobListing, MarketInsights, Profile

TOP_N = 15


def generate_insights(listings: tuple[JobListing, ...], profile: Profile) -> MarketInsights:
    # Matched exactly as matching.py scores them, so the two never disagree.
    matchers = [skill_matcher(f"{listing.title} {listing.description}") for listing in listings]
    skill_counts: Counter[str] = Counter()
    for skill in profile.all_skills:
        count = sum(1 for mentions in matchers if mentions(skill))
        if count:
            skill_counts[skill] = count

    title_counts: Counter[str] = Counter(
        listing.title.strip() for listing in listings if listing.title.strip()
    )

    return MarketInsights(
        generated_at=datetime.now(UTC),
        top_skills=tuple(skill_counts.most_common(TOP_N)),
        top_titles=tuple(title_counts.most_common(TOP_N)),
        listing_count=len(listings),
    )
