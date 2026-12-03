"""The scheduled job (twice a week): fetch from every configured source, match against the
profile, regenerate market insights and advancement guidance, save.

Run by `career pipeline` — both the scheduled Container Apps Job
(terraform/main.container-apps-job.tf) and the app's own "refresh now"
button call this same function, so there is exactly one implementation of
what a refresh does.
"""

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

logger = logging.getLogger(__name__)

# A "new" listing no source has returned for this long is taken to have been
# filled or withdrawn. Long enough that one source being down for a few days
# doesn't empty the queue; short enough that the cache doesn't grow forever.
STALE_AFTER = timedelta(days=14)

# How long an answer to one source's copy of a job still covers another
# source's copy (see _drop_answered_elsewhere). Long enough for the same
# advert to turn up on a second board; short enough that an agency's
# "DevOps Engineer" dismissed months ago doesn't hide its next one.
ANSWER_COVERS_FOR = timedelta(days=30)


def _configured_sources() -> list[str]:
    return [name.strip() for name in settings().job_sources.split(",") if name.strip()]


def _prune(
    listings: Iterable[JobListing],
    sources: set[str],
    fetched: Iterable[JobListing] = (),
) -> list[JobListing]:
    """Drop "new" listings from sources no longer configured, or not seen lately.

    A source that returned anything at all this run is taken to be up, so a
    "new" listing of its that it no longer returns has been withdrawn —
    dropped now rather than after `STALE_AFTER`, which would leave its card
    linking to an advert that 404s. A source that returned nothing (down, or
    no key) leaves its listings to `STALE_AFTER` instead, and so does one in
    `sources.PARTIAL`, whose search returns only a shifting top N.

    Anything the person has already acted on (reviewed/applied/dismissed) is
    kept regardless — that's their own record, not the cache's.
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
    )


def _collapse_reposts(listings: Iterable[JobListing]) -> list[JobListing]:
    """Keep one "new" listing per advert a recruiter has reposted.

    Recruiters repost the same advert every few days, and a board gives each
    repost its own job id, so de-duplicating on (source, external_id) alone
    leaves several identical cards — of which the older ones' links tend to
    have been taken down. Listings with the same title, company, location
    and salary are taken to be one advert: the most recently posted "new"
    copy is kept, or none at all if the person has already acted on any
    copy, since a repost of something dismissed or applied for isn't news.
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
    """Drop a "new" listing already acted on under another source.

    The same advert reaches the app from more than one source (Google lists
    Reed's adverts too), and each source gives it its own id, so the person's
    answer to one copy doesn't reach the other. Across sources the location
    and salary are written differently, so the title and company alone
    decide it — which an agency reusing one title for many roles would also
    match, so only an answer seen within `ANSWER_COVERS_FOR` counts, and
    never one with no company. Within one source `_collapse_reposts`'
    stricter key still applies.
    """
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
            except (httpx.HTTPError, ValueError) as exc:
                # One source being briefly unreachable, or answering with
                # something that isn't JSON, should not lose the others'
                # listings for the day.
                logger.warning("fetching from %s failed: %s", name, exc)
    return listings


def _fill_descriptions(fetched: list[JobListing], cached: Iterable[JobListing]) -> list[JobListing]:
    """Swap each fetched listing's search snippet for its full advert.

    A listing cached with its full advert already reuses it, so a source's
    per-listing request is made once per listing — not once a day for every
    listing a search still returns. A failed request keeps the snippet and
    is retried on the next run.
    """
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
                        # Search still returns it, but the advert itself has
                        # been taken down — its link would 404 too.
                        logger.info("%s's advert has been withdrawn; skipping it", listing.key)
                        continue
                    logger.warning("fetching %s's full advert failed: %s", listing.key, exc)
                    description = None
                except httpx.HTTPError as exc:
                    logger.warning("fetching %s's full advert failed: %s", listing.key, exc)
                    description = None
                if description:
                    listing = replace(listing, description=description, full_description=True)
            filled.append(listing)
    return filled


def rescore() -> None:
    """Score the stored listings against the profile as it is now.

    Local: no job board and no model. The profile is read inside the change, so
    a retry after a conflict scores against the newest one.
    """

    def change(current: JobsDocument) -> JobsDocument:
        profile, _ = store.load_profile()
        return current.with_listings(score_all(current.listings, profile))

    store.update_jobs(change)


def run_pipeline(*, with_guidance: bool = True) -> JobsDocument:
    """Fetch, match, regenerate insights and (unless told not to) guidance.

    `with_guidance=False` is the Jobs page's "refresh now": the advancement
    guidance is one LLM call that takes longer than everything else put
    together, and a person waiting on new listings doesn't need it redone —
    the scheduled job and the Insights page's refresh still generate it.
    """
    profile, _ = store.load_profile()
    fetched = _fill_descriptions(
        _fetch_all(profile.preferences.usable()), store.load_jobs()[0].listings
    )

    def merge(current: JobsDocument) -> JobsDocument:
        nonlocal profile
        # Upsert on (source, external_id): a listing seen before keeps its
        # status (new/reviewed/dismissed/applied) rather than reverting to
        # "new" every day it's still posted, and keeps when it was first
        # seen, but everything else about it — description, match score —
        # refreshes from the latest fetch.
        by_key = {listing.key: listing for listing in current.listings}
        for listing in fetched:
            existing = by_key.get(listing.key)
            if existing is None:
                listing = replace(listing, first_seen=listing.fetched_at)
            else:
                listing = replace(listing, status=existing.status, first_seen=existing.seen_since)
            by_key[listing.key] = listing

        # Read again: fetching takes a while, and preferences saved meanwhile
        # have already re-scored the list (`rescore`), which scoring against the
        # ones this run started with would undo. The guidance below uses it too.
        profile, _ = store.load_profile()
        kept = _collapse_reposts(_prune(by_key.values(), set(_configured_sources()), fetched))
        scored = score_all(tuple(kept), profile)
        updated = current.with_listings(scored)
        return updated.with_insights(generate_insights(scored, profile))

    result = store.update_jobs(merge)

    # Outside `merge`, which update_jobs may re-run on an ETag conflict —
    # a slow LLM call there would be repeated with it, and would widen the
    # window for the conflict in the first place.
    if with_guidance:
        if result.insights is None:
            # `merge` always sets them. Loud rather than skipped, so a change
            # that breaks that doesn't silently stop the guidance.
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
