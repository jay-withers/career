"""Reed.co.uk's job seeker search API.

Filters server-side on location, distance, salary and contract type from
`JobPreferences`, one request per desired title (two for contract roles).
Search results carry a truncated description, so `describe` fetches the full
advert, once per listing.
"""

from __future__ import annotations

import html
import logging
import re
from datetime import date, datetime
from itertools import product

import httpx

from ..model import JobListing, JobPreferences
from ..settings import optional_secret
from .base import listing

logger = logging.getLogger(__name__)

URL = "https://www.reed.co.uk/api/1.0/search"
DETAILS_URL = "https://www.reed.co.uk/api/1.0/jobs/{job_id}"
RESULTS_PER_QUERY = 100
# One search per flag: Reed doesn't say whether sending two means either or both.
_TYPE_FLAGS = {"permanent": ("permanent",), "contract": ("contract", "temp")}


def _parse_date(value: str | None) -> date | None:
    # Reed writes dates as dd/mm/yyyy.
    if not value:
        return None
    try:
        return datetime.strptime(value, "%d/%m/%Y").date()
    except ValueError:
        return None


def _salary(figure: float | None) -> float | None:
    """An annual salary; Reed gives a day or hourly rate in the same field."""
    return figure if figure and figure >= 1000 else None


_TAG_RE = re.compile(r"<[^>]+>")


def _plain_text(markup: str) -> str:
    # Tags become spaces, so "<li>Azure</li><li>AKS</li>" stays two words.
    return " ".join(html.unescape(_TAG_RE.sub(" ", markup)).split())


def describe(client: httpx.Client, listing: JobListing) -> str | None:
    """The listing's full advert as plain text, or None without a key."""
    api_key = optional_secret("REED-API-KEY")
    if not api_key:
        return None
    response = client.get(DETAILS_URL.format(job_id=listing.external_id), auth=(api_key, ""))
    response.raise_for_status()
    return _plain_text(response.json().get("jobDescription", "")) or None


def fetch(client: httpx.Client, preferences: JobPreferences) -> list[JobListing]:
    api_key = optional_secret("REED-API-KEY")
    if not api_key:
        logger.info("REED-API-KEY not configured; skipping Reed")
        return []

    base_params: dict[str, str | int] = {"resultsToTake": RESULTS_PER_QUERY}
    # Without a limit, the whole country rather than Reed's default 10 miles.
    if preferences.max_distance_miles is not None:
        base_params["locationName"] = preferences.home_location
        base_params["distanceFromLocation"] = int(preferences.max_distance_miles)
    if preferences.min_salary is not None:
        base_params["minimumSalary"] = int(preferences.min_salary)

    # No desired titles, no search.
    queries = preferences.desired_titles
    if not queries:
        logger.info("no desired titles in the job preferences; skipping Reed")
        return []
    by_id: dict[str, JobListing] = {}
    flags = _TYPE_FLAGS.get(preferences.contract_type)
    by_type = [{flag: "true"} for flag in flags] if flags else [{}]
    found_by = preferences.contract_type if flags else None
    for keywords, type_params in product(queries, by_type):
        params = {**base_params, **type_params, "keywords": keywords}
        response = client.get(URL, params=params, auth=(api_key, ""))
        response.raise_for_status()
        for result in response.json().get("results", []):
            job_id = str(result.get("jobId", ""))
            if not job_id or job_id in by_id:
                continue
            by_id[job_id] = listing(
                source="reed",
                external_id=job_id,
                title=result.get("jobTitle", ""),
                company=result.get("employerName", ""),
                location=result.get("locationName", ""),
                url=result.get("jobUrl", ""),
                description=result.get("jobDescription", ""),
                posted_date=_parse_date(result.get("date")),
                raw_payload={**result, "type_search": found_by} if found_by else result,
                salary_min=_salary(result.get("minimumSalary")),
                salary_max=_salary(result.get("maximumSalary")),
            )

    logger.info("reed: fetched %d listing(s) across %d quer(ies)", len(by_id), len(queries))
    return list(by_id.values())
