"""What a save does when storage misbehaves, through the real Azure library and the app's forms."""

from __future__ import annotations

import random
import urllib.error
from collections import Counter
from collections.abc import Iterator
from datetime import date

import httpx
import pytest
import respx
from azure.core.exceptions import AzureError, ResourceNotFoundError

from career import advancement, store
from career import settings as settings_module
from career.model import (
    Certification,
    JobListing,
    JobPreferences,
    JobsDocument,
    Profile,
    Role,
)
from career.sources import google, reed
from career.sources.base import listing

from . import fake_storage
from .browser import Browser
from .fake_storage import JOBS, PROFILE, Storage, cuts_off, refuses, times_out
from .test_api import _signed_in

ACME = Role(company="Acme", title="Engineer", started=date(2020, 1, 1), skills=("Go",))
AZ104 = Certification(name="AZ-104", issuing_org="Microsoft")

ADDS = [
    ("/profile/roles", "Add role", {"company": "New", "title": "Lead", "started": "2024-01-01"}),
    ("/profile/certifications", "Add certification", {"name": "New"}),
]


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> Storage:
    return fake_storage.install(monkeypatch)


def _tab(path: str) -> Browser:
    return Browser(_signed_in()).open(path)


def _names() -> list[str]:
    profile = store.load_profile()[0]
    return [r.company for r in profile.roles] + [c.name for c in profile.certifications]


# --- a save that landed, but whose reply was lost -------------------------------------


@pytest.mark.parametrize("stored", [None, Profile(extra_skills=("Go",))], ids=["create", "update"])
@pytest.mark.parametrize(("path", "button", "typed"), ADDS)
def test_an_add_whose_reply_was_lost_is_stored_once(storage, path, button, typed, stored) -> None:
    if stored:
        store.save_profile(stored)
    tab = _tab(path)
    storage.requests.clear()
    storage.lose_reply()
    tab.press(button, typed)

    assert _names() == ["New"]
    assert "Saved." in tab.text
    # The library's own retry is what was refused.
    assert storage.requests.count(("PUT", PROFILE)) == 2


CHANGES = [
    ("/profile/roles", "Yes, delete Engineer at Acme", {}, ["AZ-104"], "Deleted."),
    ("/profile/certifications", "Yes, delete AZ-104", {}, ["Acme"], "Deleted."),
    ("/profile/roles", "Save", {"company": "Globex"}, ["Globex", "AZ-104"], "Saved."),
    ("/profile/certifications", "Save", {"name": "AZ-305"}, ["Acme", "AZ-305"], "Saved."),
]


@pytest.mark.parametrize(("path", "button", "typed", "left", "notice"), CHANGES)
def test_a_delete_or_edit_whose_reply_was_lost_says_it_worked(
    storage, path, button, typed, left, notice
) -> None:
    store.save_profile(Profile(roles=(ACME,), certifications=(AZ104,)))
    tab = _tab(path)
    storage.lose_reply()
    tab.press(button, typed)

    assert _names() == left
    assert tab.response.status_code == 200
    assert notice in tab.text


# --- another writer --------------------------------------------------------------------


def _another_writer_adds(storage: Storage, name: str, landed: set[str] | None = None) -> None:
    """Someone else's save, landing just before the next write reaches storage."""

    def lands(_request: object) -> None:
        stored = Profile.from_json(storage.blobs[PROFILE][0].decode())
        added = stored.with_certification(Certification(name=name, issuing_org=""))
        storage.put(PROFILE, added.to_json().encode())
        if landed is not None:
            landed.add(name)

    storage.before.append(("PUT", PROFILE, lands))


def test_another_writers_change_and_this_one_are_both_kept(storage) -> None:
    store.save_profile(Profile())
    tab = _tab("/profile/roles")
    _another_writer_adds(storage, "Theirs")
    tab.press("Add role", ADDS[0][2])
    assert "Saved." in tab.text
    assert _names() == ["New", "Theirs"]


def test_a_reply_lost_on_the_second_try_is_still_a_save(storage) -> None:
    store.save_profile(Profile())
    tab = _tab("/profile/roles")
    _another_writer_adds(storage, "Theirs")
    # The write beaten to it lands nothing, so its reply arrives.
    storage.after.append(("PUT", PROFILE, lambda _request: None))
    storage.lose_reply()
    tab.press("Add role", ADDS[0][2])
    assert "Saved." in tab.text
    assert _names() == ["New", "Theirs"]


def test_two_conflicts_in_a_row_are_not_reported_as_a_save(storage) -> None:
    store.save_profile(Profile())
    for name in ("Theirs", "Theirs too"):
        _another_writer_adds(storage, name)
    with pytest.raises(store.ConflictError):
        store.update_profile(lambda p: p.with_role(ACME))

    tab = _tab("/profile/roles")
    for name in ("A third", "A fourth"):
        _another_writer_adds(storage, name)
    tab.press("Add role", ADDS[0][2])
    assert tab.response.status_code == 409
    assert "so this was not saved" in tab.text
    assert _names() == ["Theirs", "Theirs too", "A third", "A fourth"]


@pytest.mark.parametrize("fault", [times_out, refuses(503, "ServerBusy")], ids=["timeout", "503"])
def test_two_conflicts_then_a_failed_reread_still_give_back_the_form(storage, fault) -> None:
    store.save_profile(Profile())
    tab = _crashing_tab("/profile/roles")

    def then_reads_fail(_request: object) -> None:
        # One read's worth of tries, so that the page itself can be shown.
        storage.before += [("GET", PROFILE, fault)] * 4

    for name in ("Theirs", "Theirs too"):
        _another_writer_adds(storage, name)
    storage.after += [
        ("PUT", PROFILE, lambda _request: None),
        ("PUT", PROFILE, then_reads_fail),
    ]
    tab.press("Add role", ADDS[0][2])

    assert tab.response.status_code == 409
    assert tab.form("Add role").fields["title"] == "Lead"
    assert "may have been saved" in tab.response.text
    assert "was not saved" not in tab.response.text


# --- storage that fails -----------------------------------------------------------------


def _crashing_tab(path: str) -> Browser:
    """A tab that is shown a crash as the 500 it is."""
    tab = _tab(path)
    tab.client._transport.raise_server_exceptions = False  # type: ignore[attr-defined]
    return tab


FAULTS = {
    "timeout": times_out,
    "429": refuses(429, "TooManyRequests"),
    "503": refuses(503, "ServerBusy"),
    "403": refuses(403, "AuthorizationFailure"),
    "cut off": cuts_off,
}


@pytest.mark.parametrize("fault", FAULTS.values(), ids=FAULTS)
@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_a_save_storage_failed_is_not_reported_as_one(storage, method, fault) -> None:
    store.save_profile(Profile(roles=(ACME,)))
    stored = storage.blobs[PROFILE]
    tab = _crashing_tab("/profile/roles")
    storage.fail(method, PROFILE, fault)
    tab.press("Add role", ADDS[0][2])

    assert tab.response.status_code == 500
    assert "Saved." not in tab.text
    assert storage.blobs[PROFILE] == stored


@pytest.mark.parametrize("fault", FAULTS.values(), ids=FAULTS)
def test_a_failed_read_is_not_an_empty_document(storage, fault) -> None:
    store.save_profile(Profile(roles=(ACME,)))
    tab = _crashing_tab("/profile/roles")
    for blob, load in (
        (PROFILE, store.load_profile),
        (PROFILE, store.load_profile_raw),
        (JOBS, store.load_jobs),
    ):
        storage.before.clear()
        storage.fail("GET", blob, fault)
        with pytest.raises(AzureError):
            load()
    storage.before.clear()
    storage.fail("GET", PROFILE, fault)
    assert tab.open("/profile/roles").response.status_code == 500


def test_a_write_that_landed_but_was_never_confirmed_is_not_reported_as_a_save(storage) -> None:
    tab = _crashing_tab("/profile/roles")
    storage.after += [("PUT", PROFILE, times_out)] * 20
    tab.press("Add role", ADDS[0][2])
    assert tab.response.status_code == 500


@pytest.mark.parametrize("load", [store.load_profile, store.load_profile_raw, store.load_jobs])
def test_a_missing_container_is_not_an_empty_document(storage, load) -> None:
    assert load() in (None, (Profile(), None), (JobsDocument(), None))
    storage.missing_containers = True
    with pytest.raises(ResourceNotFoundError, match="ContainerNotFound"):
        load()


# --- the second write, and the model ---------------------------------------------------------


def _listing(source: str, external_id: str) -> JobListing:
    return listing(
        source=source, external_id=external_id, title=f"Engineer {external_id}", company="Acme",
        location="Southampton", url="", description="Terraform", posted_date=None, raw_payload={},
    )  # fmt: skip


def _jobs() -> set[tuple[str, str]]:
    return {listing.key for listing in store.load_jobs()[0].listings}


@pytest.mark.parametrize("fault", FAULTS.values(), ids=FAULTS)
@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_a_delete_stands_when_the_jobs_cannot_be_rescored(storage, method, fault) -> None:
    store.save_profile(Profile(roles=(ACME,), certifications=(AZ104,)))
    store.save_jobs(JobsDocument(listings=(_listing("google", "1"),)))
    tab = _tab("/profile/roles")
    storage.fail(method, JOBS, fault)
    tab.press("Yes, delete Engineer at Acme")

    assert "Saved, but the job list" in tab.text
    assert _names() == ["AZ-104"]
    storage.before.clear()
    assert _jobs() == {("google", "1")}


def test_a_failed_model_call_keeps_the_profile_and_the_jobs(storage, monkeypatch) -> None:
    store.save_profile(Profile(roles=(ACME,)))
    store.save_jobs(JobsDocument(listings=(_listing("google", "1"),)))
    tab = _crashing_tab("/insights")

    def down(*_args: object) -> None:
        raise urllib.error.URLError("model down")

    monkeypatch.setattr(advancement, "_complete", down)
    monkeypatch.setenv("AI_ENDPOINT", "https://oai-test.openai.azure.com/")
    settings_module.settings.cache_clear()
    tab.press("Refresh now")

    assert tab.response.status_code == 500
    assert _names() == ["Acme"]
    assert _jobs() == {("google", "1")}
    assert store.load_jobs()[0].insights is not None


# --- at random -----------------------------------------------------------------------------


class Chaos:
    """Adds and deletes through the forms, with storage failing or another writer getting in first.

    A writer landing between a lost reply and the library's retry is left out: the
    store can't then tell its own write from theirs.
    """

    def __init__(self, storage: Storage, seed: int) -> None:
        self.storage = storage
        self.random = random.Random(seed)  # noqa: S311
        self.client = _signed_in()
        self.client._transport.raise_server_exceptions = False  # type: ignore[attr-defined]
        self.count = 0
        # Certifications by what was said of them; one a failed save touched may be either.
        self.kept: set[str] = set()
        self.gone: set[str] = set()
        self.trace: list[str] = []

    def name(self, whose: str) -> str:
        self.count += 1
        return f"{whose} {self.count}"

    def trouble(self) -> None:
        kind = self.random.choice(
            ["none", "lost", "beaten", "beaten, lost", "beaten twice", "down"]
        )
        if kind == "down":
            method = self.random.choice(["GET", "PUT"])
            fault = self.random.choice(list(FAULTS))
            tries = self.random.choice([1, 20])
            kind = f"{method} {fault} x{tries}"
            self.storage.before += [(method, PROFILE, FAULTS[fault])] * tries
        self.trace.append(kind)
        if "beaten" in kind:
            for _ in range(2 if "twice" in kind else 1):
                _another_writer_adds(self.storage, self.name("Theirs"), self.kept)
        if kind == "beaten, lost":
            self.storage.after.append(("PUT", PROFILE, lambda _request: None))
        if "lost" in kind:
            self.storage.lose_reply()

    def step(self) -> None:
        tab = Browser(self.client).open("/profile/certifications")
        deleting = bool(self.kept) and self.random.random() < 0.4
        name = self.random.choice(sorted(self.kept)) if deleting else self.name("Mine")
        self.trouble()
        self.kept.discard(name)
        if deleting:
            tab.press(f"Yes, delete {name}")
        else:
            tab.press("Add certification", {"name": name})
        said_so = bool(tab.response.history)
        self.trace.append(
            f"{'delete' if deleting else 'add'} {name}: {'done' if said_so else 'no'}"
        )
        if said_so:
            (self.gone if deleting else self.kept).add(name)
        self.storage.before.clear()
        self.storage.after.clear()
        self.check()

    def check(self) -> None:
        stored = Counter(_names())
        story = "\n".join(self.trace)
        assert max(stored.values(), default=1) == 1, f"stored twice: {stored}\n{story}"
        assert self.kept <= stored.keys(), f"lost {self.kept - stored.keys()}\n{story}"
        assert not self.gone & stored.keys(), f"came back {self.gone & stored.keys()}\n{story}"


@pytest.mark.parametrize("seed", range(4))
def test_a_save_reported_as_done_is_stored_exactly_once(storage, seed) -> None:
    chaos = Chaos(storage, seed)
    for _ in range(16):
        chaos.step()
    # So a change to the forms can't leave this testing nothing.
    assert chaos.kept and chaos.gone


# --- the jobs, when one part of a run fails ------------------------------------------------


@pytest.fixture
def boards(monkeypatch: pytest.MonkeyPatch, storage: Storage) -> Iterator[dict[str, respx.Route]]:
    """Both boards answering with one new job each, and one already cached from each."""
    monkeypatch.setenv("JOB_SOURCES", "google,reed")
    monkeypatch.setenv("SERPAPI_API_KEY", "key")
    monkeypatch.setenv("REED_API_KEY", "key")
    settings_module.settings.cache_clear()
    settings_module.optional_secret.cache_clear()
    store.save_profile(
        Profile(roles=(ACME,), preferences=JobPreferences(desired_titles=("Engineer",)))
    )
    store.save_jobs(JobsDocument(listings=(_listing("google", "old"), _listing("reed", "old"))))
    with respx.mock(assert_all_called=False) as web:
        web.get(google.ACCOUNT_URL).respond(json={"total_searches_left": 250})
        found = {"job_id": "new", "title": "Google's", "company_name": "Initech"}
        advert = web.get(reed.DETAILS_URL.format(job_id="new"))
        advert.respond(json={"jobDescription": "Terraform"})
        web.get(reed.DETAILS_URL.format(job_id="old")).respond(404)
        yield {
            "google": web.get(google.SEARCH_URL).respond(json={"jobs_results": [found]}),
            "reed": web.get(reed.URL).respond(
                json={"results": [{"jobId": "new", "jobTitle": "Reed's", "employerName": "Globex"}]}
            ),
            "advert": advert,
        }


BOARD_FAULTS = {
    "timeout": {"side_effect": httpx.ReadTimeout("no reply")},
    "500": {"return_value": httpx.Response(500)},
    "not JSON": {"return_value": httpx.Response(200, text="<html>")},
    "a list": {"return_value": httpx.Response(200, json=["odd"])},
}


@pytest.mark.parametrize("fault", BOARD_FAULTS.values(), ids=BOARD_FAULTS)
@pytest.mark.parametrize(("down", "up"), [("google", "reed"), ("reed", "google")])
def test_one_board_failing_keeps_the_others_jobs(boards, down, up, fault) -> None:
    boards[down].mock(**fault)
    tab = _crashing_tab("/jobs").press("Refresh now")

    assert tab.response.status_code == 200
    # The board that answered replaces its own; the one that didn't keeps what it had.
    assert {(up, "new"), (down, "old")} <= _jobs()
    assert (down, "new") not in _jobs()
    assert _names() == ["Acme"]


@pytest.mark.parametrize("fault", BOARD_FAULTS.values(), ids=BOARD_FAULTS)
def test_a_full_advert_that_cannot_be_read_loses_no_jobs(boards, fault) -> None:
    boards["advert"].mock(**fault)
    tab = _crashing_tab("/jobs").press("Refresh now")

    assert tab.response.status_code == 200
    assert {("google", "new"), ("reed", "new")} <= _jobs()
