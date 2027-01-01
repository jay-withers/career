"""The scheduled pipeline: fetch, match, regenerate insights and guidance, save."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import httpx

from . import store
from .advancement import generate_guidance
from .insights import generate_insights
from .matching import score_all
from .model import JobListing, JobPreferences, JobsDocument
from .settings import settings
from .sources import DESCRIBERS, PARTIAL, REGISTRY
from .sources.base import failure

logger = logging.getLogger(__name__)

# Long enough to ride out a source being down for a few days.
STALE_AFTER = timedelta(days=14)

# How long an answer to one source's copy of a job covers another source's.
ANSWER_COVERS_FOR = timedelta(days=30)

# A board that is down, or answers with something other than its usual JSON.
BOARD_ERRORS = (httpx.HTTPError, ValueError, TypeError, AttributeError)


def _configured_sources() -> list[str]:
    return [name.strip() for name in settings().job_sources.split(",") if name.strip()]


def _prune(
    listings: Iterable[JobListing],
    sources: set[str],
    fetched: Iterable[JobListing] = (),
) -> list[JobListing]:
    """Drop "new" listings from sources no longer configured, or not seen lately.

    A source that returned anything this run is up, so a listing it no longer
    returns is withdrawn now. Anything the person acted on is kept.
    """
    fetched_keys = {listing.key for listing in fetched}
    answered = {source for source, _ in fetched_keys} - PARTIAL
    cutoff = datetime.now(UTC) - STALE_AFTER
    return [
        listing
        for listing in listings
        if listing.status != "new"
        or (
            listing.source in sources
            and listing.fetched_at >= cutoff
            and (listing.source not in answered or listing.key in fetched_keys)
        )
    ]


def _repost_key(listing: JobListing) -> tuple[object, ...]:
    return (
        listing.source,
        " ".join(listing.title.casefold().split()),
        " ".join(listing.company.casefold().split()),
        " ".join(listing.location.casefold().split()),
        listing.salary_min,
        listing.salary_max,
        # A day rate isn't a salary, but still tells two adverts apart.
        *(_stated_pay(listing) if listing.salary_min is listing.salary_max is None else ()),
    )


def _stated_pay(listing: JobListing) -> tuple[object, ...]:
    raw = listing.raw_payload
    extensions = raw.get("detected_extensions") or {}
    return raw.get("minimumSalary"), raw.get("maximumSalary"), extensions.get("salary")


def _collapse_reposts(listings: Iterable[JobListing]) -> list[JobListing]:
    """Keep one "new" listing per advert a recruiter has reposted under new ids.

    None at all if the person already acted on any copy.
    """
    groups: dict[tuple[object, ...], list[JobListing]] = {}
    for listing in listings:
        groups.setdefault(_repost_key(listing), []).append(listing)

    def recency(listing: JobListing) -> tuple[date, datetime]:
        return (listing.posted_date or date.min, listing.fetched_at)

    kept = []
    for group in groups.values():
        acted_on = [listing for listing in group if listing.status != "new"]
        kept.extend(acted_on or [max(group, key=recency)])
    return _drop_answered_elsewhere(kept)


def _same_job_key(listing: JobListing) -> tuple[str, str]:
    return (
        " ".join(listing.title.casefold().split()),
        " ".join(listing.company.casefold().split()),
    )


def _drop_answered_elsewhere(listings: list[JobListing]) -> list[JobListing]:
    """Drop a "new" listing already acted on under another source, by title and
    company, within `ANSWER_COVERS_FOR`."""
    cutoff = datetime.now(UTC) - ANSWER_COVERS_FOR
    answered: dict[tuple[str, str], set[str]] = {}
    for listing in listings:
        if listing.status != "new" and listing.company.strip() and listing.fetched_at >= cutoff:
            answered.setdefault(_same_job_key(listing), set()).add(listing.source)
    return [
        listing
        for listing in listings
        if listing.status != "new"
        or not answered.get(_same_job_key(listing), set()) - {listing.source}
    ]


def _fetch_all(preferences: JobPreferences) -> list:
    configured = _configured_sources()
    listings = []
    with httpx.Client(timeout=30.0) as client:
        for name in configured:
            fetch = REGISTRY.get(name)
            if fetch is None:
                logger.warning("unknown job source %r in JOB_SOURCES; skipping", name)
                continue
            try:
                listings.extend(fetch(client, preferences))
            except BOARD_ERRORS as exc:
                # One source failing shouldn't lose the others' listings.
                logger.warning("fetching from %s failed: %s", name, failure(exc))
    return listings


def _fill_descriptions(fetched: list[JobListing], cached: Iterable[JobListing]) -> list[JobListing]:
    """Swap each fetched listing's search snippet for its full advert, once per listing."""
    known = {listing.key: listing for listing in cached if listing.full_description}
    filled = []
    with httpx.Client(timeout=30.0) as client:
        for listing in fetched:
            if (previous := known.get(listing.key)) is not None:
                listing = replace(listing, description=previous.description, full_description=True)
            elif (describe := DESCRIBERS.get(listing.source)) is not None:
                try:
                    description = describe(client, listing)
                except httpx.HTTPStatusError as exc:
                    if exc.response.status_code == httpx.codes.NOT_FOUND:
                        # Search still returns it, but the advert has been taken down.
                        logger.info("%s's advert has been withdrawn; skipping it", listing.key)
                        continue
                    logger.warning(
                        "fetching %s's full advert failed: %s", listing.key, failure(exc)
                    )
                    description = None
                except BOARD_ERRORS as exc:
                    logger.warning(
                        "fetching %s's full advert failed: %s", listing.key, failure(exc)
                    )
                    description = None
                if description:
                    listing = replace(listing, description=description, full_description=True)
            filled.append(listing)
    return filled


def rescore() -> None:
    """Score the stored listings against the profile as it is now, without fetching."""

    def change(current: JobsDocument) -> JobsDocument:
        profile, _ = store.load_profile()
        return current.with_listings(score_all(current.listings, profile))

    store.update_jobs(change)


def run_pipeline(*, with_guidance: bool = True) -> JobsDocument:
    """Fetch, match, regenerate insights and (unless told not to) the slow LLM guidance."""
    profile, _ = store.load_profile()
    fetched = _fill_descriptions(
        _fetch_all(profile.preferences.usable()), store.load_jobs()[0].listings
    )

    def merge(current: JobsDocument) -> JobsDocument:
        nonlocal profile
        # Upsert on (source, external_id): a listing seen before keeps its
        # status and first sighting; everything else refreshes.
        by_key = {listing.key: listing for listing in current.listings}
        for listing in fetched:
            existing = by_key.get(listing.key)
            if existing is None:
                listing = replace(listing, first_seen=listing.fetched_at)
            else:
                listing = replace(listing, status=existing.status, first_seen=existing.seen_since)
            by_key[listing.key] = listing

        # Read again: preferences saved during the fetch have already rescored the list.
        profile, _ = store.load_profile()
        kept = _collapse_reposts(_prune(by_key.values(), set(_configured_sources()), fetched))
        scored = score_all(tuple(kept), profile)
        updated = current.with_listings(scored)
        return updated.with_insights(generate_insights(scored, profile))

    result = store.update_jobs(merge)

    # Outside `merge`, which may re-run on a conflict and would repeat the slow LLM call.
    if with_guidance:
        if result.insights is None:
            # `merge` always sets them; loud, so a break doesn't silently stop the guidance.
            raise RuntimeError("the merged jobs document has no insights")
        guidance = generate_guidance(profile, result.insights)
        if guidance is not None:
            result = store.update_jobs(lambda current: current.with_guidance(guidance))

    logger.info(
        "pipeline complete: %d listing(s) fetched, %d total cached",
        len(fetched),
        len(result.listings),
    )
    return result
