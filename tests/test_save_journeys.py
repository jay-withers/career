"""Whole saves from the pages when storage or a board misbehaves, beyond one plain fault."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import httpx
import pytest
import respx

from career import settings as settings_module
from career import store
from career.model import Certification, JobListing, JobPreferences, JobsDocument, Profile, Role
from career.sources import google, reed
from career.sources.base import listing

from . import fake_storage
from .browser import Browser
from .fake_storage import JOBS, PROFILE, Storage, refuses
from .test_api import _client, _signed_in

ACME = Role(company="Acme", title="Engineer", started=date(2020, 1, 1), skills=("Go",))
AZ104 = Certification(name="AZ-104", issuing_org="Microsoft")
STORED = Profile(roles=(ACME,), certifications=(AZ104,))
NEW_ROLE = {"company": "New", "title": "Lead", "started": "2024-01-01"}


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> Storage:
    return fake_storage.install(monkeypatch)


def _tab(path: str) -> Browser:
    tab = Browser(_signed_in())
    tab.client._transport.raise_server_exceptions = False  # type: ignore[attr-defined]
    return tab.open(path)


def _profile() -> Profile:
    return store.load_profile()[0]


def _names() -> list[str]:
    profile = _profile()
    return [r.company for r in profile.roles] + [c.name for c in profile.certifications]


def _job(external_id: str = "1", source: str = "google") -> JobListing:
    return listing(
        source=source, external_id=external_id, title=f"Engineer {external_id}", company="Acme",
        location="Southampton", url="", description="Terraform", posted_date=None, raw_payload={},
    )  # fmt: skip


def _other_writer(storage: Storage, change, *, on_try: int = 1) -> None:
    """Someone else's save, landing just before the `on_try`th write reaches storage."""

    def lands(_request: object) -> None:
        stored = Profile.from_json(storage.blobs[PROFILE][0].decode())
        storage.put(PROFILE, change(stored).to_json().encode())

    storage.before += [("PUT", PROFILE, lambda _request: None)] * (on_try - 1)
    storage.before.append(("PUT", PROFILE, lands))


def _theirs(profile: Profile) -> Profile:
    return replace(profile, extra_skills=(*profile.extra_skills, "Theirs"))


# --- the reply is lost, and another writer saves before the library's retry ------------------


TWICE = pytest.mark.xfail(
    strict=True, reason="needs an id per save to know our own write under another writer's"
)


@pytest.mark.parametrize(
    ("path", "button", "typed", "left"),
    [
        pytest.param(
            "/profile/roles", "Add role", NEW_ROLE, ["Acme", "New", "AZ-104"], marks=TWICE
        ),
        pytest.param(
            "/profile/certifications",
            "Add certification",
            {"name": "B"},
            ["Acme", "AZ-104", "B"],
            marks=TWICE,
        ),
        ("/profile/roles", "Save", {"company": "Globex"}, ["Globex", "AZ-104"]),
        ("/profile/certifications", "Save", {"name": "AZ-305"}, ["Acme", "AZ-305"]),
        pytest.param("/profile/roles", "Yes, delete Engineer at Acme", {}, ["AZ-104"], marks=TWICE),
        pytest.param("/profile/certifications", "Yes, delete AZ-104", {}, ["Acme"], marks=TWICE),
    ],
    ids=["add role", "add cert", "edit role", "edit cert", "delete role", "delete cert"],
)
def test_a_lost_reply_then_another_writer_still_applies_once(
    storage, path, button, typed, left
) -> None:
    store.save_profile(STORED)
    tab = _tab(path)
    storage.lose_reply()
    _other_writer(storage, _theirs, on_try=2)
    tab.press(button, typed)

    assert _names() == left
    assert _profile().extra_skills == ("Theirs",)
    assert tab.response.status_code == 200


# --- a lost reply, on saves that are easy to mistake for one another --------------------------


def test_a_second_identical_role_is_added_though_its_reply_was_lost(storage) -> None:
    same = replace(ACME, company="New", title="Lead", started=date(2024, 1, 1), skills=())
    store.save_profile(Profile(roles=(same,)))
    tab = _tab("/profile/roles")
    storage.lose_reply()
    tab.press("Add role", NEW_ROLE)
    assert _profile().roles == (same, same)


def test_deleting_one_of_two_identical_roles_leaves_the_other(storage) -> None:
    store.save_profile(Profile(roles=(ACME, ACME)))
    tab = _tab("/profile/roles")
    storage.lose_reply()
    tab.press("Yes, delete Engineer at Acme")
    assert _profile().roles == (ACME,)
    assert "Deleted." in tab.text


def test_awkward_text_is_recognised_as_already_saved(storage) -> None:
    text = 'Line one\r\nZoë 🚀 e\u0301 \u2028 "quoted" \\ </script>'
    tab = _tab("/profile/roles")
    storage.lose_reply()
    tab.press("Add role", {**NEW_ROLE, "company": "Zoë & 株式会社", "description": text})
    [role] = _profile().roles
    assert role.company == "Zoë & 株式会社"
    assert "🚀" in role.description
    assert "Saved." in tab.text


def test_skills_and_preferences_survive_a_lost_reply(storage) -> None:
    store.save_profile(STORED)
    tab = _tab("/profile/skills")
    box = next(name for form in tab.forms for name in form.fields if name.startswith("add_"))
    storage.lose_reply()
    # "Add" is the first list's button, but what is typed in every box is saved.
    tab.press("Add", {box: "Bash", "add_extra": "Rust"})
    assert "Saved." in tab.text
    assert _profile().extra_skills == ("Rust",)

    tab.open("/profile/preferences")
    storage.lose_reply()
    tab.press("Save", {"min_salary": "61500"})
    assert "Saved." in tab.text
    assert _profile().preferences.min_salary == 61500
    assert _profile().roles == (replace(ACME, skills=("Go", "Bash")),)


def test_a_lost_reply_to_the_rescoring_is_not_a_failed_rescoring(storage) -> None:
    store.save_profile(STORED)
    store.save_jobs(JobsDocument(listings=(_job(),)))
    tab = _tab("/profile/roles")
    storage.lose_reply(JOBS)
    tab.press("Yes, delete Engineer at Acme")
    assert "Deleted." in tab.text


def test_moving_a_job_and_undoing_it_survive_lost_replies(storage) -> None:
    store.save_profile(STORED)
    store.save_jobs(JobsDocument(listings=(_job("1"), _job("2"))))
    tab = _tab("/jobs?show_excluded=true")
    form = next(f for f in tab.forms if f.action == "/jobs/status")
    label, name, value = form.buttons[0]
    moved_id = form.fields["external_id"]
    storage.lose_reply(JOBS)
    tab.press(label)
    assert tab.response.status_code == 200
    statuses = {j.external_id: j.status for j in store.load_jobs()[0].listings}
    moved_to = value if name == "new_status" else form.fields["new_status"]
    assert moved_to != "new"
    assert statuses[moved_id] == moved_to
    assert sorted(statuses.values()) == sorted([moved_to, "new"])

    storage.lose_reply(JOBS)
    tab.press("Undo")
    assert tab.response.status_code == 200
    assert {j.status for j in store.load_jobs()[0].listings} == {"new"}


# --- a real conflict over the same entry -----------------------------------------------------


def test_an_edit_to_a_role_someone_just_deleted_is_refused_with_what_was_typed(storage) -> None:
    store.save_profile(STORED)
    tab = _tab("/profile/roles")
    _other_writer(storage, lambda p: _theirs(p.without_role_at(0)))
    tab.press("Save", {"company": "Globex"})
    assert tab.response.status_code == 409
    assert "Globex" in tab.text
    assert _names() == ["AZ-104"]
    assert _profile().extra_skills == ("Theirs",)


def test_a_delete_of_a_role_someone_just_edited_does_not_delete_it(storage) -> None:
    store.save_profile(STORED)
    tab = _tab("/profile/roles")
    _other_writer(storage, lambda p: p.with_role_at(0, replace(ACME, title="Chief")))
    tab.press("Yes, delete Engineer at Acme")
    assert tab.response.status_code == 409
    assert [r.title for r in _profile().roles] == ["Chief"]


def test_a_conflict_that_cannot_be_checked_is_not_reported_as_a_save(storage) -> None:
    store.save_profile(STORED)
    tab = _tab("/profile/roles")

    def lands_then_reads_fail(_request: object) -> None:
        storage.put(PROFILE, _theirs(STORED).to_json().encode())
        storage.fail("GET", PROFILE, refuses(503, "ServerBusy"))

    storage.before.append(("PUT", PROFILE, lands_then_reads_fail))
    tab.press("Add role", NEW_ROLE)
    assert tab.response.status_code >= 400
    storage.before.clear()
    assert _names() == ["Acme", "AZ-104"]


# --- nothing stored, and storage that is not there ---------------------------------------------

PAGES = ["/", "/profile/roles", "/profile/certifications", "/profile/skills",
         "/profile/preferences", "/jobs", "/insights"]  # fmt: skip


@pytest.mark.parametrize("where", ["azure", "local"])
def test_a_first_run_opens_every_page_and_takes_a_first_save(monkeypatch, where) -> None:
    if where == "azure":
        fake_storage.install(monkeypatch)
    tab = _tab("/")
    for path in PAGES:
        assert tab.open(path).response.status_code == 200, path
    tab.open("/profile/roles").press("Add role", NEW_ROLE)
    assert "Saved." in tab.text
    assert _names() == ["New"]


@pytest.mark.parametrize("path", PAGES)
def test_no_page_shows_an_empty_document_when_the_container_is_missing(storage, path) -> None:
    storage.missing_containers = True
    assert _tab(path).response.status_code >= 500


def test_a_missing_container_is_not_ready_and_takes_no_save(storage) -> None:
    tab = _tab("/profile/roles")
    storage.missing_containers = True
    tab.press("Add role", NEW_ROLE)
    assert tab.response.status_code >= 500
    assert _client().get("/readyz").status_code == 503


@pytest.mark.parametrize("stored", [b"", b'{"roles": ['], ids=["empty", "half"])
def test_a_broken_stored_profile_is_not_an_empty_one(storage, stored) -> None:
    if stored:
        storage.put(PROFILE, stored)
    else:
        # An empty blob: the service refuses the library's ranged read with a 416.
        storage.fail("GET", PROFILE, refuses(416, "InvalidRange"))
    with pytest.raises(Exception):  # noqa: B017
        store.load_profile()


# --- a board that answers with gaps ------------------------------------------------------------

FULL = {
    "google": {"job_id": "new", "title": "Google's", "company_name": "Initech", "location": "Bath",
               "description": "Terraform"},
    "reed": {"jobId": "new", "jobTitle": "Reed's", "employerName": "Globex",
             "locationName": "Bath", "jobDescription": "Terraform"},
}  # fmt: skip


@pytest.mark.parametrize(
    ("board", "gap"),
    [(b, k) for b, advert in FULL.items() for k in advert if k not in ("job_id", "jobId")],
)
def test_a_null_in_one_boards_advert_loses_no_other_boards_jobs(
    storage, monkeypatch, board, gap
) -> None:
    monkeypatch.setenv("JOB_SOURCES", "google,reed")
    monkeypatch.setenv("SERPAPI_API_KEY", "key")
    monkeypatch.setenv("REED_API_KEY", "key")
    settings_module.settings.cache_clear()
    settings_module.optional_secret.cache_clear()
    store.save_profile(
        Profile(roles=(ACME,), preferences=JobPreferences(desired_titles=("Engineer",)))
    )
    adverts = {**FULL, board: {**FULL[board], gap: None}}
    other = "reed" if board == "google" else "google"
    with respx.mock(assert_all_called=False) as web:
        web.get(google.ACCOUNT_URL).respond(json={"total_searches_left": 250})
        web.get(google.SEARCH_URL).respond(json={"jobs_results": [adverts["google"]]})
        web.get(reed.URL).respond(json={"results": [adverts["reed"]]})
        web.get(reed.DETAILS_URL.format(job_id="new")).mock(return_value=httpx.Response(500))
        tab = _tab("/jobs").press("Refresh now")
    assert tab.response.status_code == 200
    assert (other, "new") in {j.key for j in store.load_jobs()[0].listings}
