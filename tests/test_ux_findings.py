"""The UX review's findings, tested from the request through the pages."""

from __future__ import annotations

import json
import pathlib
import re
from dataclasses import replace
from datetime import date, timedelta

import pytest

from career import settings as settings_module
from career import store
from career.digest import build_digest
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


# --- the profile's pages ----------------------------------------------------------

TODAY = date.today()


def _order(page: Browser, *names: str) -> list[str]:
    """`names` in the order the page's cards are titled with them."""
    titles = re.findall(r'class="card-title">(.*?)</div>', page.text, re.S)
    return [name for title in titles for name in names if name in title]


@pytest.mark.parametrize("path", ["/profile/roles", "/profile/skills"])
def test_roles_are_listed_newest_first_with_current_ones_on_top(path: str) -> None:
    def held(title: str, started: int, ended: date | None) -> Role:
        return Role(company="Acme", title=title, started=date(started, 1, 1), ended=ended)

    roles = (
        held("Newest", 2020, date(2021, 1, 1)),
        held("Current", 2015, None),
        held("Leaving", 2016, TODAY + timedelta(days=30)),
        held("Oldest", 2010, date(2011, 1, 1)),
    )
    store.save_profile(Profile(roles=roles))

    names = [role.title for role in roles]
    assert _order(_tab(path), *names) == ["Leaving", "Current", "Newest", "Oldest"]
    assert store.load_profile()[0].roles == roles


def test_certifications_are_listed_newest_first_with_undated_ones_last() -> None:
    certs = (
        Certification("Undated", ""),
        Certification("Newer", "", issued=date(2024, 1, 1)),
        Certification("Older", "", issued=date(2020, 1, 1)),
    )
    store.save_profile(Profile(certifications=certs))
    page = _tab("/profile/certifications")
    assert _order(page, "Undated", "Newer", "Older") == ["Newer", "Older", "Undated"]

    page.press("Save", {"issuing_org": "CNCF"}, name="Older")
    page.press("Yes, delete Newer")
    assert store.load_profile()[0].certifications == (
        certs[0],
        replace(certs[2], issuing_org="CNCF"),
    )


SECTIONS = ["roles", "certifications", "skills", "preferences"]


def test_the_profile_page_is_a_tile_for_each_section_and_each_links_back() -> None:
    tiles = re.findall(r'<a class="card tile" href="/profile/(\w+)"', _tab("/profile").text)
    assert tiles == SECTIONS
    for name in SECTIONS:
        assert '<a class="back" href="/profile">' in _tab(f"/profile/{name}").text


@pytest.mark.parametrize(
    ("days", "says"),
    [(-1, "Expired"), (0, "Expires soon:"), (90, "Expires soon:"), (91, "Expires")],
)
def test_a_certification_says_whether_it_has_expired(days: int, says: str) -> None:
    expires = TODAY + timedelta(days=days)
    store.save_profile(Profile(certifications=(replace(CERT, expires=expires),)))

    assert f">{says} {expires:%b %Y}</span>" in _tab("/profile/certifications").text


@pytest.mark.parametrize(
    ("stored", "href"),
    [
        ("https://credly.com/b/1?a=b", "https://credly.com/b/1?a=b"),
        ("HTTP://credly.com", "HTTP://credly.com"),
        (" www.credly.com/b/1 ", "https://www.credly.com/b/1"),
        ("//credly.com:443/b", "https://credly.com:443/b"),
        ("javascript:alert(1)", None),
        ("javascript:alert(1)//credly.com", None),
        ("JavaScript://credly.com/%0aalert(1)", None),
        ("java\tscript:alert(1)", None),
        ("data:text/html,x", None),
        ("mailto:me@example.com", None),
        ("/jobs", None),
        ("see my email", None),
        ("https://see my email", None),
        ("https://[", None),
        ("https://", None),
        ("https://me@example.com", None),
        ("http://localhost:8000/b", "http://localhost:8000/b"),
        ("", None),
        (None, None),
    ],
)
def test_a_credential_link_only_ever_goes_to_a_website(stored: str, href: str | None) -> None:
    store.save_profile(Profile(certifications=(replace(CERT, credential_url=stored),)))

    [title] = re.findall(
        r'class="card-title">(.*?)</div>', _tab("/profile/certifications").text, re.S
    )
    assert "CKA" in title
    assert re.findall(r'href="(.*?)"', title) == ([] if href is None else [href])


def test_a_credential_link_that_is_not_a_web_address_is_refused_when_typed() -> None:
    page = _tab("/profile/certifications")
    page.press("Add certification", {"name": "CKA", "credential_url": "javascript:alert(1)"})
    assert page.response.status_code == 422
    assert "Credential URL isn&#39;t a web address" in page.text

    page.press("Add certification", {"credential_url": "credly.com/b/1"})
    [cert] = store.load_profile()[0].certifications
    assert cert.credential_url == "credly.com/b/1"


def test_a_stored_credential_link_that_is_not_a_web_address_holds_up_no_other_edit() -> None:
    odd = replace(CERT, credential_url="javascript:alert(1)")
    store.save_profile(Profile(certifications=(odd,)))
    page, again = _tab("/profile/certifications"), _tab("/profile/certifications")
    edited = replace(odd, issuing_org="Linux Foundation")

    for tab in (page, again):  # pressed twice
        tab.press("Save", {"issuing_org": "Linux Foundation"})
        assert tab.response.status_code == 200
        assert store.load_profile()[0].certifications == (edited,)

    page.press("Save", {"credential_url": "javascript:alert(2)"})
    assert page.response.status_code == 422
    assert store.load_profile()[0].certifications == (edited,)


@pytest.mark.parametrize(
    ("url", "links"),
    [("https://jobs.example.com/1", 1), ("javascript:alert(1)", 0), ("", 0)],
)
def test_a_job_links_only_to_a_website_on_its_card_and_in_the_email(url: str, links: int) -> None:
    listing = _listing(url=url, match_score=80.0)
    store.save_jobs(JobsDocument(listings=(listing,)))
    email = build_digest(Profile(), store.load_jobs()[0], listing.fetched_at)

    for page in (_tab("/jobs").text, _tab("/").text, email.html):
        assert len(re.findall(r"<a [^>]*>Platform Engineer</a>", page)) == links
        assert "Platform Engineer" in page
        assert "javascript:" not in page
    assert email.text.count("https://jobs.example.com/1") == links
    assert "javascript:" not in email.text
