"""Every stored record is retrievable through `/mcp`, a page at a time, and nothing secret is."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import fields, is_dataclass, replace
from datetime import UTC, date, datetime, timedelta
from itertools import count
from types import NoneType
from typing import Any, get_args, get_origin, get_type_hints

import pytest
from fastapi.testclient import TestClient

from career import store
from career.api.main import create_app
from career.model import JobListing, JobsDocument, Profile

from .test_mcp import CALLS, INITIALIZE, TOKEN, answer, call, job, records, rpc

# Fields deliberately not sent, as (class, field name).
WITHHELD: set[tuple[type, str]] = {
    # The job board's own copy of the advert the listing's fields already carry.
    (JobListing, "raw_payload"),
}


@pytest.fixture(autouse=True)
def token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MCP_TOKEN", TOKEN)


@pytest.fixture
def client():
    with TestClient(create_app(), base_url="https://testserver") as entered:
        yield entered


def filled(kind: Any, numbers: Iterator[int]) -> Any:
    """A `kind` with a value of its own in every field, however deep.

    Every string is a web address, so a link sent through `web_link` comes back as stored.
    """
    if isinstance(kind, type) and is_dataclass(kind):
        hints = get_type_hints(kind)
        return kind(**{f.name: filled(hints[f.name], numbers) for f in fields(kind)})
    args = get_args(kind)
    if NoneType in args:
        return filled(next(a for a in args if a is not NoneType), numbers)
    if get_origin(kind) is tuple:
        if Ellipsis in args:
            return (filled(args[0], numbers),)
        return tuple(filled(a, numbers) for a in args)
    if get_origin(kind) is dict:
        return {filled(args[0], numbers): filled(str, numbers)}
    if kind is bool:
        return True
    n = next(numbers)
    if kind is datetime:
        return datetime(2026, 1, 1, tzinfo=UTC) + timedelta(hours=n)
    if kind is date:
        return date(2026, 1, 1) + timedelta(days=n)
    return {str: f"https://example.com/{n}", int: 1000 + n, float: 1000.5 + n}[kind]


def plain(value: Any) -> Any:
    """`value` as JSON would carry it, less what is withheld."""
    if is_dataclass(value):
        return {
            f.name: plain(getattr(value, f.name))
            for f in fields(value)
            if (type(value), f.name) not in WITHHELD
        }
    if isinstance(value, dict):
        return {k: plain(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [plain(v) for v in value]
    if isinstance(value, date):
        return value.isoformat()
    return value


def covers(sent: Any, stored: Any) -> bool:
    if isinstance(stored, dict):
        return isinstance(sent, dict) and all(
            k in sent and covers(sent[k], v) for k, v in stored.items()
        )
    if isinstance(stored, list):
        return (
            isinstance(sent, list) and len(sent) == len(stored) and all(map(covers, sent, stored))
        )
    return type(sent) is type(stored) and sent == stored


def test_every_field_of_every_stored_record_can_be_fetched(client, monkeypatch):
    numbers = count()
    profile = filled(Profile, numbers)
    jobs = filled(JobsDocument, numbers)
    monkeypatch.setattr(store, "load_profile", lambda: (profile, None))
    monkeypatch.setattr(store, "load_jobs", lambda: (jobs, None))

    answers = [records(client, "career_profile"), records(client, "market_insights")]
    answers.append(
        {
            "listings": [
                records(client, "job_listing", source=j.source, external_id=j.external_id)[
                    "listing"
                ]
                for j in jobs.listings
            ]
        }
    )

    stored = {
        f.name: plain(getattr(document, f.name))
        for document in (profile, jobs)
        for f in fields(document)
        if (type(document), f.name) not in WITHHELD
    }
    for name, value in stored.items():
        assert any(name in a and covers(a[name], value) for a in answers), name


def test_a_card_is_the_whole_listing_but_its_advert(client, monkeypatch):
    jobs = filled(JobsDocument, count())
    monkeypatch.setattr(store, "load_jobs", lambda: (jobs, None))
    cards = records(client, "job_listings", status="any", include_excluded=True)["listings"]
    without_advert = [
        {k: v for k, v in plain(j).items() if k != "description"} for j in jobs.listings
    ]
    assert covers(cards, without_advert)


def test_secrets_and_the_raw_payload_are_never_sent(client, monkeypatch):
    names = (
        "SERPAPI_API_KEY",
        "REED_API_KEY",
        "DEEPSEEK_API_KEY",
        "RESEND_API_KEY",
        "DIGEST_TO",
        "R2_ACCESS_KEY_ID",
        "R2_SECRET_ACCESS_KEY",
        "BACKUP_AGE_DRILL_KEY",
        "COOKIE_SECRET",
    )
    secrets = [f"zz-secret-{name.lower()}" for name in names]
    for name, value in zip(names, secrets, strict=True):
        monkeypatch.setenv(name, value)
    store.save_profile(Profile())
    store.save_jobs(JobsDocument(listings=(job("good", 50.0, raw_payload={"via": "zz-raw"}),)))

    said = [answer(client, tool, **arguments) for tool, arguments in CALLS]
    said += [rpc(client, "tools/list").text, rpc(client, "initialize", INITIALIZE).text]
    for text in said:
        for secret in (*secrets, "zz-raw", TOKEN, "test-passcode"):
            assert secret not in text


def many(how_many: int, **changes: Any) -> None:
    store.save_jobs(
        JobsDocument(listings=tuple(job(f"j{n:03}", 50.0, **changes) for n in range(how_many)))
    )


def test_a_cut_answer_says_so_and_how_to_get_the_rest(client):
    many(5)
    pages = [records(client, "job_listings", limit=2, offset=offset) for offset in (0, 2, 4)]
    assert [len(page["listings"]) for page in pages] == [2, 2, 1]
    assert all(page["total"]["listings"] == 5 for page in pages)
    assert len({c["external_id"] for page in pages for c in page["listings"]}) == 5
    for page, offset in zip(pages[:2], (2, 4), strict=True):
        (note,) = page["cut"]
        assert note.startswith("listings:")
        assert "with the same arguments" in note and f"offset={offset}" in note
    assert "cut" not in pages[2]


def test_a_long_list_is_cut_without_being_asked(client):
    many(150)
    page = records(client, "job_listings")
    assert len(page["listings"]) <= 100 < page["total"]["listings"]
    assert "cut" in page


@pytest.mark.parametrize(("held", "cut"), [(19, False), (20, False), (21, True)])
def test_a_list_is_called_cut_only_when_something_is_left(client, held, cut):
    many(held)
    assert ("cut" in records(client, "job_listings", limit=20)) is cut


@pytest.mark.parametrize("offset", [5, 6, 10**30])
def test_a_page_past_the_end_is_empty_and_still_counts(client, offset):
    many(5)
    page = records(client, "job_listings", offset=offset)
    assert page["listings"] == []
    assert page["total"]["listings"] == 5
    assert "cut" not in page


@pytest.mark.parametrize("arguments", [{"limit": 0}, {"limit": 10**9}, {"offset": -1}])
def test_a_silly_page_is_a_clear_error(client, arguments):
    failed, text = call(client, "job_listings", **arguments)
    assert failed
    assert next(iter(arguments)) in text


@pytest.mark.parametrize("limit", [None, 1, 7])
def test_following_the_cut_notes_reaches_every_listing_once(client, limit):
    """Every score ties, so only a stable order keeps the pages apart."""
    many(230)
    arguments = {} if limit is None else {"limit": limit}
    seen: list[str] = []
    offset = 0
    while True:
        page = records(client, "job_listings", offset=offset, **arguments)
        seen += [c["external_id"] for c in page["listings"]]
        if "cut" not in page:
            break
        (offset,) = {int(note.split("offset=")[1].split()[0]) for note in page["cut"]}
    assert len(seen) == len(set(seen)) == 230


def test_a_filtered_list_is_paged_within_its_filter(client):
    store.save_jobs(
        JobsDocument(
            listings=tuple(
                replace(job(f"j{n}", 50.0), source="reed" if n % 2 else "google") for n in range(10)
            )
        )
    )
    page = records(client, "job_listings", source="reed", limit=2)
    assert page["total"]["listings"] == 5
    assert all(c["source"] == "reed" for c in page["listings"])
    assert all("with the same arguments and offset=2" in note for note in page["cut"])


def test_no_stored_document_has_appeared_that_the_tools_were_not_told_about():
    """A new stored document needs a tool, or a deliberate line here saying why not."""
    loaders = {name for name in dir(store) if name.startswith("load_")}
    assert loaders == {"load_profile", "load_profile_raw", "load_jobs"}
