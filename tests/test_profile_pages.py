"""The profile pages from outside: order, the right entry changed, and links."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from urllib.parse import urlsplit

import pytest

from career import store
from career.model import Certification, Profile, Role

from .browser import Browser
from .test_api import _client, login_data

ROLES = (
    Role(company="Middle", title="Dev", started=date(2018, 1, 1), ended=date(2020, 1, 1)),
    Role(company="Newest", title="Dev", started=date(2022, 1, 1), skills=("Go",)),
    Role(company="Oldest", title="Dev", started=date(2010, 1, 1), ended=date(2018, 1, 1)),
)
CERTS = (
    Certification(name="Middle", issuing_org="Org", issued=date(2018, 1, 1)),
    Certification(name="Undated", issuing_org="Org"),
    Certification(name="Newest", issuing_org="Org", issued=date(2022, 1, 1)),
    Certification(name="Oldest", issuing_org="Org", issued=date(2010, 1, 1)),
)


def _open(path: str, profile: Profile) -> Browser:
    store.save_profile(profile)
    client = _client()
    client.post("/login", data=login_data(client, "test-passcode"))
    return Browser(client).open(path)


def _order(text: str, names: list[str]) -> list[str]:
    return sorted(names, key=lambda name: text.index(name))


@pytest.mark.parametrize("path", ["/profile/roles", "/profile/skills"])
def test_roles_are_newest_first_whatever_order_they_were_added(path: str) -> None:
    tab = _open(path, Profile(roles=ROLES))
    assert _order(tab.text, ["Oldest", "Middle", "Newest"]) == ["Newest", "Middle", "Oldest"]


def test_certifications_are_newest_first_and_one_without_a_date_still_shows() -> None:
    tab = _open("/profile/certifications", Profile(certifications=CERTS))
    assert _order(tab.text, ["Oldest", "Middle", "Newest"]) == ["Newest", "Middle", "Oldest"]
    assert "Undated" in tab.text


@pytest.mark.parametrize("company", ["Newest", "Middle", "Oldest"])
def test_editing_then_deleting_a_role_changes_only_that_one(company: str) -> None:
    tab = _open("/profile/roles", Profile(roles=ROLES))
    tab.press("Save", {"title": "Changed"}, company=company)
    after = {r.company: r for r in store.load_profile()[0].roles}
    assert {c for c, r in after.items() if r.title == "Changed"} == {company}
    assert after["Newest"].skills == ("Go",)

    tab.press(f"Yes, delete Changed at {company}")
    left = {r.company for r in store.load_profile()[0].roles}
    assert left == {"Newest", "Middle", "Oldest"} - {company}


@pytest.mark.parametrize("name", ["Newest", "Middle", "Oldest", "Undated"])
def test_editing_then_deleting_a_certification_changes_only_that_one(name: str) -> None:
    tab = _open("/profile/certifications", Profile(certifications=CERTS))
    tab.press("Save", {"issuing_org": "Changed"}, name=name)
    changed = {c.name for c in store.load_profile()[0].certifications if c.issuing_org == "Changed"}
    assert changed == {name}

    tab.press(f"Yes, delete {name}")
    left = {c.name for c in store.load_profile()[0].certifications}
    assert left == {c.name for c in CERTS} - {name}


@pytest.mark.parametrize("company", ["Newest", "Middle", "Oldest"])
def test_a_skill_lands_on_the_role_it_was_typed_under(company: str) -> None:
    tab = _open("/profile/skills", Profile(roles=ROLES))
    box = re.search(rf'<input[^>]*aria-label="[^"]*{company}[^"]*"[^>]*>', tab.text)
    assert box, f"no box names {company}"
    name = re.search(r'name="([^"]+)"', box[0])
    assert name
    tab.press("Save", {name[1]: "Rust"})
    has_it = {r.company for r in store.load_profile()[0].roles if "Rust" in r.skills}
    assert has_it == {company}


@pytest.mark.parametrize(("days", "expired"), [(-1, True), (1, False), (400, False)])
def test_only_a_certification_past_its_date_says_expired(days: int, expired: bool) -> None:
    expires = datetime.now(UTC).date() + timedelta(days=days)
    cert = Certification(name="C", issuing_org="Org", issued=date(2020, 1, 1), expires=expires)
    tab = _open("/profile/certifications", Profile(certifications=(cert,)))
    assert ("Expired " in tab.text) is expired


def _external_links(text: str) -> list[str]:
    return [h for h in re.findall(r'<a[^>]*href="([^"]*)"', text) if not re.match(r"/(?!/)", h)]


@pytest.mark.parametrize(
    "typed", ["example.com/cert/1", "www.example.com", "example.com:8443/x", "//example.com/x"]
)
def test_a_link_typed_without_a_scheme_works(typed: str) -> None:
    tab = _open("/profile/certifications", Profile())
    tab.press("Add certification", {"name": "C", "issuing_org": "O", "credential_url": typed})
    [link] = _external_links(tab.open("/profile/certifications").text)
    assert urlsplit(link).scheme == "https"
    assert (urlsplit(link).hostname or "").endswith("example.com")


UNSAFE = [
    "javascript:alert(1)",
    "JavaScript:alert(1)",
    " javascript:alert(1)",
    "java\tscript:alert(1)",
    "\x01javascript:alert(1)",
    "data:text/html,x",
    "file:///etc/passwd",
    "ftp://example.com",
    "javascript://example.com/%0aalert(1)",
]


@pytest.mark.parametrize("url", UNSAFE)
@pytest.mark.parametrize("stored", [True, False])
def test_a_credential_link_only_goes_to_http_or_https(url: str, stored: bool) -> None:
    cert = Certification(name="C", issuing_org="O", credential_url=url)
    tab = _open("/profile/certifications", Profile(certifications=(cert,) if stored else ()))
    if not stored:
        tab.press("Add certification", {"name": "C", "issuing_org": "O", "credential_url": url})
    links = _external_links(tab.open("/profile/certifications").text)
    assert [x for x in links if not x.lower().startswith(("http://", "https://"))] == []


def test_two_identical_roles_keep_their_own_skills() -> None:
    twin = Role(company="Twin", title="Dev", started=date(2015, 1, 1))
    roles = (*ROLES, replace(twin, skills=("First",)), replace(twin, skills=("Second",)))
    tab = _open("/profile/skills", Profile(roles=roles))
    tab.press("Remove First")
    assert [r.skills for r in store.load_profile()[0].roles if r.company == "Twin"] == [
        (),
        ("Second",),
    ]
