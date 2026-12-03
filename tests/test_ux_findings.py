"""The UX review's findings, tested from the request through the pages."""

from __future__ import annotations

import json
import pathlib
from dataclasses import replace
from datetime import date

import pytest

from career import settings as settings_module
from career import store
from career.model import Certification, JobPreferences, JobsDocument, Profile, Role

from .browser import Browser
from .test_api import _signed_in
from .test_forms import _listing

ROLE = Role(company="Acme", title="Engineer", started=date(2020, 1, 1), skills=("Go",))
CERT = Certification(name="CKA", issuing_org="CNCF", issued=date(2022, 1, 1))
LIMITED = JobPreferences(max_distance_miles=30)


def _tab(path: str) -> Browser:
    return Browser(_signed_in()).open(path)


def _store_odd(section: str, name: str, value: object) -> None:
    """Change one stored value by hand, past every check."""
    path = pathlib.Path(settings_module.settings().local_profile_path)
    stored = json.loads(
        Profile(roles=(ROLE,), certifications=(CERT,), preferences=LIMITED).to_json()
    )
    target = stored[section] if section == "preferences" else stored[section][0]
    target[name] = value
    path.write_text(json.dumps(stored), encoding="utf-8")


@pytest.mark.parametrize(
    ("path", "section", "name", "value"),
    [
        ("/profile/preferences", "preferences", "min_salary", "65000"),
        ("/profile/preferences", "preferences", "max_distance_miles", "30"),
        ("/profile/preferences", "preferences", "home_location", None),
        ("/profile/roles", "roles", "title", None),
        ("/profile/certifications", "certifications", "name", None),
    ],
)
def test_the_page_that_could_fix_an_odd_stored_value_still_opens(
    path: str, section: str, name: str, value: object
) -> None:
    _store_odd(section, name, value)

    assert _tab(path).response.status_code == 200


@pytest.mark.parametrize("blank", ["​", "⁠﻿"])
def test_a_name_of_only_invisible_characters_is_blank(blank: str) -> None:
    page = _tab("/profile/roles")
    page.press("Add role", {"company": blank, "title": "Engineer", "started": "2024-01-01"})

    assert page.response.status_code == 422
    assert store.load_profile()[0].roles == ()


@pytest.mark.parametrize("external_id", ["a/b", "x/../y", "a?b=1&c", "a#b", "a%2Fb", " a+b", "é☕"])
def test_undo_restores_the_whole_job_list_whatever_the_id(external_id: str) -> None:
    listings = (_listing("first"), _listing(external_id), _listing(external_id, source="reed"))
    store.save_jobs(JobsDocument(listings=listings))
    before = store.load_jobs()[0]
    page = _tab("/jobs?status_filter=new&show_excluded=true")

    page.press("Applied", external_id=external_id, source="google")
    moved = [i.key for i in store.load_jobs()[0].listings if i.status == "applied"]
    assert moved == [("google", external_id)]

    page.press("Undo")
    assert store.load_jobs()[0] == before


def test_a_role_edited_on_a_page_older_than_a_new_skill_keeps_the_skill() -> None:
    store.save_profile(Profile(roles=(ROLE,)))
    stale = _tab("/profile/roles")
    store.save_profile(Profile(roles=(replace(ROLE, skills=("Go", "Rust")),)))

    stale.press("Save", {"title": "Lead"}, company="Acme")

    assert store.load_profile()[0].roles == (replace(ROLE, title="Lead", skills=("Go", "Rust")),)


# --- round 2 --------------------------------------------------------------------


def _salary() -> float | None:
    return store.load_profile()[0].preferences.min_salary


@pytest.mark.parametrize(
    ("path", "section", "name", "value"),
    [
        ("/profile/preferences", "preferences", "home_location", 5),
        pytest.param("/profile/preferences", "preferences", "min_salary", 10**400, id="huge"),
        ("/profile/roles", "roles", "title", 5),
        ("/profile/roles", "roles", "company", 5),
        ("/profile/certifications", "certifications", "name", 5),
    ],
)
def test_a_page_opens_with_a_name_town_or_salary_of_the_wrong_type(
    path: str, section: str, name: str, value: object
) -> None:
    store.save_jobs(JobsDocument(listings=(_listing(),)))
    _store_odd(section, name, value)

    assert _tab(path).response.status_code == 200


def test_an_old_preferences_page_does_not_overwrite_a_newer_salary_unasked() -> None:
    old = _tab("/profile/preferences")
    _tab("/profile/preferences").press("Save", {"min_salary": "80000"})

    old.press("Save", {"min_salary": "90000"})
    assert old.response.status_code == 409
    assert _salary() == 80000

    old.press("Save")
    assert _salary() == 90000


def test_a_change_made_after_a_refusal_is_not_overwritten_unasked_either() -> None:
    old = _tab("/profile/preferences")
    other = _tab("/profile/preferences")
    other.press("Save", {"min_salary": "80000"})
    old.press("Save")
    assert old.response.status_code == 409
    other.press("Save", {"min_salary": "81000"})

    old.press("Save")
    assert _salary() == 81000
