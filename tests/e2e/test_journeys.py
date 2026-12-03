"""What a person does with career, in a real browser."""

from __future__ import annotations

import uuid
from urllib.parse import urlparse

import pytest
from appkit import testing
from playwright.sync_api import Page, expect

from .conftest import PASSCODE

# Every screen in the nav, with the seeded profile and jobs behind it. A page
# that renders but trips the CSP, or throws in its script, fails the autouse
# console check. The refresh buttons on /jobs and /insights call out to job
# boards and the model, so no journey presses them.
PAGES = [
    "/",
    "/profile/roles",
    "/profile/certifications",
    "/profile/skills",
    "/profile/preferences",
    "/jobs",
    "/insights",
]


def test_a_page_without_a_session_goes_to_login(page: Page) -> None:
    page.goto("/jobs")
    assert urlparse(page.url).path == "/login"


def test_the_wrong_passcode_is_refused_and_the_right_one_lets_you_in(
    page: Page, console_errors: list[str]
) -> None:
    page.goto("/login")
    page.fill('input[name="passcode"]', "not-it")
    # The refusal is a 401, which Chromium logs as a failed resource load.
    # Waited for, so it lands before the clear below rather than after it.
    with page.expect_console_message(lambda message: "401" in message.text):
        page.click('form[action="/login"] [type="submit"]')
    assert urlparse(page.url).path == "/login"
    assert all(
        error.startswith("Failed to load resource") and "401" in error for error in console_errors
    ), console_errors
    console_errors.clear()

    testing.log_in(page, PASSCODE)
    assert urlparse(page.url).path != "/login"


@pytest.mark.parametrize("path", PAGES)
def test_every_page_renders_cleanly(signed_in: Page, path: str) -> None:
    response = signed_in.goto(path)
    assert response is not None
    assert response.status == 200, path
    # goto follows redirects: a screen that bounced elsewhere would pass on
    # the page it landed on.
    assert urlparse(signed_in.url).path == path


def test_a_new_role_is_listed_after_a_reload(signed_in: Page) -> None:
    page = signed_in
    company = f"Initech {uuid.uuid4().hex[:6]}"
    page.goto("/profile/roles")
    page.get_by_text("Add a role").click()  # the form sits in a closed <details>
    form = page.locator('form[action="/profile/roles"]')
    form.locator('input[name="company"]').fill(company)
    form.locator('input[name="title"]').fill("Platform Engineer")
    form.locator('input[name="started"]').fill("2024-02-01")
    form.locator('[type="submit"]').click()
    page.wait_for_url("**/profile/roles")

    page.reload()
    expect(page.get_by_text(company, exact=True)).to_be_visible()


def test_enter_in_a_preference_box_saves_the_whole_page(signed_in: Page) -> None:
    """Not the first button on the page, which removes a keyword."""
    page = signed_in
    page.goto("/profile/preferences")
    keywords = page.get_by_role("button", name="Remove")
    before = keywords.count()
    page.locator('input[name="min_salary"]').fill("61500")
    page.get_by_placeholder("e.g. Acme").fill(f"Hooli {uuid.uuid4().hex[:6]}")
    page.get_by_placeholder("e.g. Acme").press("Enter")
    expect(page.get_by_role("status")).to_have_text("Saved.")
    expect(keywords).to_have_count(before + 1)
    expect(page.locator('input[name="min_salary"]')).to_have_value("61500")


def _add_role(page: Page, company: str, title: str) -> None:
    page.goto("/profile/roles")
    page.get_by_text("Add a role").click()
    form = page.locator('form[action="/profile/roles"]')
    form.locator('input[name="company"]').fill(company)
    form.locator('input[name="title"]').fill(title)
    form.locator('input[name="started"]').fill("2024-02-01")
    form.locator('[type="submit"]').click()


def test_a_refused_role_opens_on_the_reason(signed_in: Page, console_errors: list[str]) -> None:
    page = signed_in
    _add_role(page, "   ", "Kept")
    expect(page.get_by_role("alert")).to_have_text("Company is needed.")
    expect(page.get_by_role("alert")).to_be_in_viewport()
    title = page.locator('form[action="/profile/roles"] input[name="title"]')
    expect(title).to_have_value("Kept")
    # The refusal is a 422, which Chromium logs as a failed resource load.
    assert all(error.startswith("Failed to load resource") for error in console_errors)
    console_errors.clear()


def test_a_role_is_deleted_in_two_steps(signed_in: Page) -> None:
    page = signed_in
    company = f"Vandelay {uuid.uuid4().hex[:6]}"
    _add_role(page, company, "Importer")
    card = page.locator(".card").filter(has_text=company)
    confirm = card.get_by_role("button", name=f"Yes, delete Importer at {company}")
    expect(confirm).to_be_hidden()
    card.get_by_text("Delete", exact=True).click()
    confirm.click()
    expect(page.get_by_role("status")).to_have_text("Deleted.")
    expect(page.get_by_text(company)).to_have_count(0)


def test_a_job_moves_and_comes_back(signed_in: Page) -> None:
    page = signed_in
    page.goto("/jobs?show_excluded=true")
    card = page.locator("article").first
    title = card.locator(".job-title").inner_text()
    card.get_by_role("button", name="Applied").click()
    notice = page.get_by_role("status")
    expect(notice).to_contain_text(f"{title} at")
    expect(page.get_by_text("Hide excluded")).to_be_visible()
    notice.get_by_role("button", name="Undo").click()
    expect(page.locator("article").get_by_role("link", name=title, exact=True)).to_be_visible()
