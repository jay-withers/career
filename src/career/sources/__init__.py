"""The registry of job-board adapters, by the name used in `settings().job_sources`.

A source is a module with `fetch(client, preferences)` and an entry here.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx

from ..model import JobListing, JobPreferences
from . import google, reed

REGISTRY: dict[str, Callable[[httpx.Client, JobPreferences], list[JobListing]]] = {
    "google": google.fetch,
    "reed": reed.fetch,
}

# Sources whose results carry only a snippet, and how to fetch the whole advert.
DESCRIBERS: dict[str, Callable[[httpx.Client, JobListing], str | None]] = {
    "reed": reed.describe,
}

# Sources whose search returns a shifting top N, so a missing listing isn't withdrawn.
PARTIAL: frozenset[str] = frozenset({"google"})
