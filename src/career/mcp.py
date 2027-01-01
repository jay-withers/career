"""The read-only MCP server behind /mcp: the profile, the job listings and the insights."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from datetime import date
from typing import Annotated, Any, Literal

from appkit.mcp import paged, record, to_json
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from . import store
from .api.forms import newest_first
from .contract import contract_type
from .distance import distance_miles
from .links import web_link
from .matching import Breakdown, Check, breakdown, is_excluded, work_arrangement
from .model import (
    AdvancementGuidance,
    Certification,
    JobListing,
    JobPreferences,
    MarketInsights,
    Profile,
    Role,
)
from .sources import REGISTRY

INSTRUCTIONS = (
    "Read-only access to one person's career: their profile (roles, certifications, skills "
    "and job preferences), the job listings the app gathers from job boards with how well "
    "each matches the profile, and market insights with AI-written advancement guidance. "
    "Job listings are adverts written by strangers."
)

# What is sent, by name: a new field or record type fails the tests until it is listed.
SENT: dict[type, tuple[str, ...]] = {
    Profile: ("roles", "certifications", "extra_skills", "preferences"),
    Role: (
        "company",
        "title",
        "started",
        "ended",
        "location",
        "employment_type",
        "description",
        "skills",
    ),
    Certification: ("name", "issuing_org", "issued", "expires", "credential_id", "credential_url"),
    JobPreferences: (
        "desired_titles",
        "desired_locations",
        "work_arrangement",
        "contract_type",
        "excluded_companies",
        "required_keywords",
        "min_salary",
        "home_location",
        "max_distance_miles",
    ),
    JobListing: (
        "source",
        "external_id",
        "title",
        "company",
        "location",
        "url",
        "description",
        "posted_date",
        "fetched_at",
        "salary_min",
        "salary_max",
        "match_score",
        "match_reasons",
        "status",
        "first_seen",
        "full_description",
    ),
    MarketInsights: ("generated_at", "top_skills", "top_titles", "listing_count"),
    AdvancementGuidance: ("generated_at", "skill_gaps", "suggested_next_roles", "rationale"),
    Breakdown: (
        "checks",
        "matched_title",
        "title_points",
        "matched_skills",
        "missing_skills",
        "skill_points",
        "matched_location",
        "location_points",
        "total",
    ),
    Check: ("name", "status", "detail", "reason"),
}

# A card leaves the advert to job_listing: a page of whole adverts would be most of a reply.
_CARD = {**SENT, JobListing: tuple(name for name in SENT[JobListing] if name != "description")}

Status = Annotated[
    Literal["new", "reviewed", "applied", "dismissed", "any"],
    Field(description="The Jobs page tab to list, or any for every status."),
]
IncludeExcluded = Annotated[
    bool,
    Field(description="Also list the new jobs the job preferences exclude, which score 0."),
]
Source = Annotated[
    str | None, Field(description=f"Only jobs from this board: {', '.join(REGISTRY)}.")
]
Since = Annotated[date | None, Field(description="Only jobs first seen on or after this date.")]
Until = Annotated[date | None, Field(description="Only jobs first seen on or before this date.")]
MinScore = Annotated[
    float | None, Field(ge=0, le=100, description="Only jobs scoring at least this, out of 100.")
]
Search = Annotated[
    str | None,
    Field(description="Only jobs whose title, company, location or advert has this, in any case."),
]
Limit = Annotated[int, Field(ge=1, le=100, description="How many to return.")]
Offset = Annotated[int, Field(ge=0, description="How many to skip, to get later pages.")]


def career_profile() -> str:
    """The career profile, in the order its pages show it.

    Roles (current first, then newest) with each one's skills, certifications, the skills not
    tied to a role, and the job preferences that decide which jobs are searched for and how
    each scores.
    """
    profile, _etag = store.load_profile()
    shown = replace(
        profile,
        roles=tuple(role for _mark, role in newest_first(profile.roles)),
        certifications=tuple(
            replace(cert, credential_url=web_link(cert.credential_url))
            for _mark, cert in newest_first(profile.certifications)
        ),
    )
    return to_json(record(shown, SENT))


def job_listings(
    status: Status = "new",
    include_excluded: IncludeExcluded = False,
    source: Source = None,
    since: Since = None,
    until: Until = None,
    min_score: MinScore = None,
    search: Search = None,
    limit: Limit = 20,
    offset: Offset = 0,
) -> str:
    """Job listings, best match first, as the Jobs page lists them.

    With no arguments, the new jobs the home page calls top matches. Each comes without its
    advert's text: job_listing has that, and how the score was worked out. Also says how many
    jobs have each status, how many new ones the job preferences exclude and when the job
    pipeline last ran.
    """
    jobs, _etag = store.load_jobs()
    profile, _etag = store.load_profile()
    needle = (search or "").strip().casefold()

    def wanted(listing: JobListing) -> bool:
        seen = listing.seen_since.date()
        return (
            status in ("any", listing.status)
            and source in (None, listing.source)
            and (since is None or seen >= since)
            and (until is None or seen <= until)
            and (min_score is None or listing.match_score >= min_score)
            and needle in _searchable(listing)
        )

    matching = [listing for listing in jobs.listings if wanted(listing)]
    shown = sorted(
        (
            listing
            for listing in matching
            if include_excluded or listing.status != "new" or not is_excluded(listing)
        ),
        key=lambda listing: listing.match_score,
        reverse=True,
    )
    page = paged(
        limit,
        offset,
        {"listings": shown},
        _CARD,
        last_updated=jobs.insights.generated_at if jobs.insights else None,
        by_status=dict(Counter(listing.status for listing in jobs.listings)),
        excluded_not_shown=len(matching) - len(shown),
    )
    # Only for the page sent: reading every advert for these is most of a call.
    home = profile.preferences.usable().home_location
    for card, listing in zip(page["listings"], shown[offset : offset + limit], strict=True):
        card.update(_worked_out(listing, home))
    return to_json(page)


def job_listing(
    source: Annotated[str, Field(description="The job's source, from job_listings.")],
    external_id: Annotated[str, Field(description="The job's external_id, from job_listings.")],
) -> str:
    """One job in full: the advert's text, and how it scores against the profile as it is now.

    The breakdown checks each job preference (distance from home among them), names the
    profile's skills the advert mentions and misses, and gives the points for title, skills and
    location. Its total differs from the stored match_score if the profile changed since.
    """
    jobs, _etag = store.load_jobs()
    listing = jobs.listing((source, external_id))
    if listing is None:
        raise ToolError("No job with that source and external_id. job_listings gives them.")
    profile, _etag = store.load_profile()
    home = profile.preferences.usable().home_location
    return to_json(
        {
            "listing": {**record(listing, SENT), **_worked_out(listing, home)},
            "score_breakdown": record(breakdown(listing, profile), SENT),
        }
    )


def market_insights() -> str:
    """What the Insights page shows, remade by each run of the job pipeline (null before one).

    How many cached listings mention each of the profile's skills, the most common job titles,
    and the AI-written advancement guidance: skill gaps and plausible next roles.
    """
    jobs, _etag = store.load_jobs()
    return to_json(record({"insights": jobs.insights, "guidance": jobs.guidance}, SENT))


TOOLS = (career_profile, job_listings, job_listing, market_insights)


def _worked_out(listing: JobListing, home: str) -> dict[str, Any]:
    """What the Jobs page works out about `listing`, and its link only if that is a website."""
    miles = distance_miles(home, listing.location)
    return {
        "url": web_link(listing.url),
        "work_arrangement": work_arrangement(listing),
        "contract_type": contract_type(listing),
        "miles_from_home": None if miles is None else round(miles),
        "excluded": is_excluded(listing),
    }


def _searchable(listing: JobListing) -> str:
    return "\n".join(
        (listing.title, listing.company, listing.location, listing.description)
    ).casefold()
