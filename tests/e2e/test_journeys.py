"""What a person does with career, in a real browser."""

from __future__ import annotations

import uuid
from typing import Literal
from urllib.parse import urlparse

import pytest
from appkit import testing
from playwright.sync_api import Dialog, Page, expect

from .conftest import PASSCODE

# Every screen in the nav; the autouse console check catches CSP and script
# errors. No journey presses a refresh button, which would call out.
PAGES = [
    "/",
    "/profile",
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
    # The 401 logs as a failed resource load, asynchronously, so it is waited for.
    with page.expect_console_message(lambda message: "401" in message.text):
        page.click('form[action="/login"] [type="submit"]')
    assert urlparse(page.url).path == "/login"
    assert all(
        error.startswith("Failed to load resource") and "401" in error for error in console_errors
    ), console_errors
    console_errors.clear()

    testing.log_in(page, PASSCODE)
    assert urlparse(page.url).path != "/login"


@pytest.mark.parametrize("width", [320, 1280])
def test_the_microsoft_button_signs_someone_in(page: Page, microsoft_url: str, width: int) -> None:
    page.set_viewport_size({"width": width, "height": 700})
    page.goto(f"{microsoft_url}/login")
    button = page.get_by_role("link", name="Sign in with Microsoft")
    microsoft, passcode = button.bounding_box(), page.get_by_label("Passcode").bounding_box()
    assert microsoft and passcode
    assert microsoft["y"] + microsoft["height"] < passcode["y"]
    assert microsoft["height"] >= 44 and microsoft["width"] == passcode["width"]
    assert page.evaluate("document.documentElement.scrollWidth - window.innerWidth") <= 0
    button.click()
    expect(page.locator("h1")).to_be_visible()
    assert page.url == f"{microsoft_url}/"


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


def test_saving_one_role_does_not_silently_drop_an_edit_to_another(signed_in: Page) -> None:
    """Kept, saved or asked about: anything but gone with "Saved." on the page."""
    page = signed_in
    first, second = (f"{name} {uuid.uuid4().hex[:6]}" for name in ("Pied", "Piper"))
    _add_role(page, first, "Engineer")
    expect(page.get_by_text(first, exact=True)).to_be_visible()
    _add_role(page, second, "Engineer")
    expect(page.get_by_text(second, exact=True)).to_be_visible()
    asked: list[str] = []

    def dismiss(dialog: Dialog) -> None:
        asked.append(dialog.type)
        dialog.dismiss()

    page.on("dialog", dismiss)

    for company, typed in ((first, "half-typed"), (second, "saved")):
        card = page.locator(".card").filter(has=page.get_by_text(company, exact=True))
        card.get_by_text("Edit", exact=True).click()
        card.locator("textarea").fill(typed)
    card.get_by_role("button", name="Save").click()
    page.wait_for_timeout(1000)

    texts = page.locator("textarea").evaluate_all("boxes => boxes.map(box => box.value)")
    assert asked or "half-typed" in texts


def test_leaving_with_something_typed_asks_first_but_saving_it_does_not(signed_in: Page) -> None:
    page = signed_in
    asked: list[str] = []

    def stay(dialog: Dialog) -> None:
        asked.append(dialog.type)
        dialog.dismiss()

    page.on("dialog", stay)
    for path, box in (
        ("/profile/preferences", 'input[name="min_salary"]'),
        ("/profile/skills", 'input[name="add_extra"]'),
    ):
        page.goto(path)
        page.locator(box).press_sequentially("77")
        page.get_by_role("link", name="Insights").click(no_wait_after=True)
        page.wait_for_timeout(500)
        assert asked == ["beforeunload"], path
        assert urlparse(page.url).path == path
        asked.clear()
        page.locator(box).press("Enter")
        expect(page.get_by_role("status")).to_have_text("Saved.")
        assert asked == [], path


def test_what_a_refused_form_gave_back_still_counts_as_unsaved(
    signed_in: Page, console_errors: list[str]
) -> None:
    page = signed_in
    _add_role(page, "   ", "Kept")
    expect(page.get_by_role("alert")).to_have_text("Company is needed.")
    page.get_by_role("alert").click()  # Chromium only asks someone who has used the page
    with page.expect_event("dialog") as dialog:
        page.on("dialog", lambda d: d.accept())
        page.get_by_role("link", name="Insights").click()
    assert dialog.value.type == "beforeunload"
    console_errors.clear()  # the refusal's 422


def test_an_excluded_job_is_not_faded(signed_in: Page) -> None:
    """Fading made its small text unreadable and its buttons look disabled."""
    page = signed_in
    page.goto("/jobs?show_excluded=true")
    card = page.locator(".job-excluded").first
    faded = """card => [card, ...card.querySelectorAll("*")].filter(
        element => getComputedStyle(element).opacity !== "1").length"""
    assert card.evaluate(faded) == 0


def test_a_refusal_with_nothing_typed_does_not_ask_on_leaving(
    signed_in: Page, console_errors: list[str]
) -> None:
    page = signed_in
    page.goto("/profile/preferences")
    page.get_by_role("button", name="Add", exact=True).first.click()
    expect(page.get_by_role("alert")).to_be_visible()
    asked: list[str] = []

    def accept(dialog: Dialog) -> None:
        asked.append(dialog.type)
        dialog.accept()

    page.on("dialog", accept)
    page.get_by_role("link", name="Back to Profile").click()
    page.wait_for_url("**/profile")
    console_errors.clear()  # the refusal is a 422, which Chromium logs

    assert asked == []


@pytest.mark.parametrize("path", ["/login", *PAGES])
def test_every_box_has_a_name(signed_in: Page, path: str) -> None:
    signed_in.goto(path)
    nameless = signed_in.locator("input:not([type=hidden]), select, textarea").evaluate_all(
        """boxes => boxes.filter(box => !box.getAttribute("aria-label")?.trim()
            && ![...box.labels].some(label => label.textContent.trim()))
            .map(box => box.outerHTML)"""
    )
    assert nameless == []
    repeated = signed_in.locator("[id]").evaluate_all(
        "all => all.map(e => e.id).filter((id, i, ids) => ids.indexOf(id) !== i)"
    )
    assert repeated == []  # a repeated id names the wrong box


@pytest.mark.parametrize(
    ("path", "targets", "width", "size"),
    [
        ("/profile/roles", "details > summary", 390, 44),
        ("/profile/certifications", "details > summary", 390, 44),
        ("/profile/skills", ".tag button", 390, 44),
        ("/profile/preferences", ".tag button", 390, 44),
        ("/profile/skills", ".tag button", 1280, 24),
    ],
)
def test_small_buttons_are_big_enough_to_press(
    signed_in: Page, path: str, targets: str, width: int, size: int
) -> None:
    signed_in.set_viewport_size({"width": width, "height": 844})
    signed_in.goto(path)
    boxes = [target.bounding_box() for target in signed_in.locator(targets).all()]
    assert boxes
    assert [b for b in boxes if b is None or b["height"] < size or b["width"] < size] == []


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_placeholders_are_dark_enough_to_read(
    signed_in: Page, scheme: Literal["light", "dark"]
) -> None:
    signed_in.emulate_media(color_scheme=scheme)
    signed_in.goto("/profile/preferences")
    contrast = signed_in.get_by_placeholder("e.g. Acme").evaluate(
        """box => {
            const light = colour => {
                const [r, g, b] = colour.match(/[\\d.]+/g).map(Number).map(v => v / 255)
                    .map(v => v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
                return 0.2126 * r + 0.7152 * g + 0.0722 * b + 0.05;
            };
            const [a, b] = [getComputedStyle(box, "::placeholder").color,
                getComputedStyle(box).backgroundColor].map(light);
            return Math.max(a, b) / Math.min(a, b);
        }"""
    )
    assert contrast >= 4.5


def test_every_box_for_a_skill_has_a_label_to_see(signed_in: Page) -> None:
    signed_in.goto("/profile/skills")
    boxes = signed_in.locator('input[name^="add_"]')
    expect(signed_in.locator("label:visible", has_text="Add a skill")).to_have_count(boxes.count())


def test_a_role_description_keeps_its_line_breaks(signed_in: Page) -> None:
    page = signed_in
    company = f"Hooli {uuid.uuid4().hex[:6]}"
    page.goto("/profile/roles")
    page.get_by_text("Add a role").click()
    form = page.locator('form[action="/profile/roles"]')
    form.get_by_label("Company").fill(company)
    form.get_by_label("Title").fill("Engineer")
    form.get_by_label("Started").fill("2024-02-01")
    form.get_by_label("Description").fill("Led:\n  - one\n  - two")
    form.get_by_role("button", name="Add role").click()
    card = page.locator(".card").filter(has=page.get_by_text(company, exact=True))
    assert card.locator("p").first.inner_text() == "Led:\n  - one\n  - two"


@pytest.mark.parametrize(
    "skill",
    [
        "Infrastructure as code and configuration management at scale",
        "Donaudampfschifffahrtsgesellschaftskapitaen",
    ],
)
def test_a_long_skill_does_not_make_a_page_scroll_sideways_on_a_phone(
    signed_in: Page, skill: str
) -> None:
    page = signed_in
    page.set_viewport_size({"width": 390, "height": 844})
    page.goto("/profile/skills")
    page.locator('input[name^="add_"]').first.fill(skill)
    page.locator('input[name^="add_"]').first.press("Enter")
    expect(page.get_by_role("status")).to_have_text("Saved.")
    widths = {}
    try:
        for path in PAGES:
            page.goto(path)
            page.locator("details").evaluate_all("all => all.forEach(d => { d.open = true; })")
            widths[path] = page.evaluate("document.documentElement.scrollWidth")
    finally:
        page.goto("/profile/skills")
        page.get_by_role("button", name=f"Remove {skill}").click()
        expect(page.get_by_role("status")).to_have_text("Saved.")
    assert {path: w for path, w in widths.items() if w > 390} == {}


def test_one_long_word_does_not_make_a_page_scroll_sideways_on_a_phone(signed_in: Page) -> None:
    page = signed_in
    page.set_viewport_size({"width": 390, "height": 844})
    word = "Donaudampfschifffahrtsgesellschaftskapitaen" + uuid.uuid4().hex[:6]
    _add_role(page, word, word)
    expect(page.get_by_role("status")).to_have_text("Saved.")
    page.goto("/profile/certifications")
    page.get_by_text("Add a certification").click()
    form = page.locator('form[action="/profile/certifications"]')
    form.get_by_label("Name").fill(word)
    form.get_by_label("Issuing organization").fill(word)
    form.get_by_role("button", name="Add certification").click()
    expect(page.get_by_role("status")).to_have_text("Saved.")
    for path in ("/profile/roles", "/profile/certifications", "/profile/skills"):
        page.goto(path)
        page.locator("details").evaluate_all("all => all.forEach(d => { d.open = true; })")
        assert page.evaluate("document.documentElement.scrollWidth") == 390, path


def test_the_contract_type_is_kept_and_can_be_put_back(signed_in: Page) -> None:
    page = signed_in
    for wanted in ("Contract only", "Any"):
        page.goto("/profile/preferences")
        page.get_by_label("Contract type", exact=True).select_option(label=wanted)
        page.get_by_role("button", name="Save", exact=True).click()
        page.goto("/jobs")
        page.goto("/profile/preferences")
        expect(page.locator("#contract_type option:checked")).to_have_text(wanted)
