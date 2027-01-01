"""What a person types is saved, or refused with the reason and given back."""

from __future__ import annotations

import re
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from career import store
from career.model import (
    Certification,
    JobListing,
    JobPreferences,
    JobsDocument,
    Profile,
    Role,
)

from .browser import Browser
from .test_api import _signed_in

ACME = Role(company="Acme", title="Engineer", started=date(2020, 1, 1), skills=("Go",))
GLOBEX = Role(company="Globex", title="Architect", started=date(2022, 1, 1), skills=("Rust",))


def _tab(path: str) -> Browser:
    return Browser(_signed_in()).open(path)


def _profile() -> Profile:
    return store.load_profile()[0]


def _listing(external_id: str = "1", **changes) -> JobListing:
    return replace(
        JobListing(
            source="google",
            external_id=external_id,
            title="Platform Engineer",
            company="Acme",
            location="Southampton",
            url="https://example.com",
            description="Terraform",
            posted_date=None,
            fetched_at=datetime.now(UTC),
        ),
        **changes,
    )


def _status(external_id: str = "1") -> str:
    return next(i.status for i in store.load_jobs()[0].listings if i.external_id == external_id)


# --- job preferences ------------------------------------------------------------


def test_saving_preferences_takes_a_typed_keyword_too() -> None:
    tab = _tab("/profile/preferences").press(
        "Save", {"min_salary": "70000", "e.g. Azure": "Azure", "e.g. Acme": "Initech"}
    )
    prefs = _profile().preferences
    assert (prefs.min_salary, prefs.required_keywords) == (70000, ("Azure",))
    assert prefs.excluded_companies == ("Initech",)
    assert "Saved." in tab.text
    # Said once: a reload may be dropping something typed since.
    assert "Saved." not in tab.open("/profile/preferences").text


def test_adding_and_removing_a_keyword_keeps_the_other_fields() -> None:
    store.save_profile(Profile(preferences=JobPreferences(desired_titles=("SRE",))))
    tab = _tab("/profile/preferences")
    tab.press("Add", {"min_salary": "70000", "e.g. Platform Engineer": "DevOps Engineer"})
    assert _profile().preferences.min_salary == 70000
    tab.press("Remove SRE", {"max_distance_miles": "25", "e.g. Azure": "AKS"})
    prefs = _profile().preferences
    assert (prefs.max_distance_miles, prefs.required_keywords) == (25, ("AKS",))
    assert prefs.desired_titles == ("DevOps Engineer",)


def test_a_preferences_page_left_open_puts_nothing_back_unasked() -> None:
    """It can't tell a box left alone from one typed back to what it said, so it
    asks: dropping a typed value and undoing another tab's are both silent."""
    stale = _tab("/profile/preferences").press("Save", {"min_salary": "60000"})
    _tab("/profile/preferences").press("Save", {"min_salary": "70000"})

    stale.press("Save", {"max_distance_miles": "25"})
    assert stale.response.status_code == 409
    assert "Minimum salary is now 70000" in stale.text
    prefs = _profile().preferences
    assert (prefs.min_salary, prefs.max_distance_miles) == (70000, None)
    assert stale.form("Save").fields["max_distance_miles"] == "25"

    # Saving again means what the boxes say.
    stale.press("Save", {"min_salary": "70000"})
    prefs = _profile().preferences
    assert (prefs.min_salary, prefs.max_distance_miles) == (70000, 25)


def test_a_preference_put_back_after_pressing_back_is_not_dropped() -> None:
    _tab("/profile/preferences").press("Save", {"min_salary": "60000"})
    restored = _tab("/profile/preferences")
    _tab("/profile/preferences").press("Save", {"min_salary": "70000"})

    restored.press("Save", {"min_salary": "60000"})
    assert restored.response.status_code == 409
    restored.press("Save")
    assert _profile().preferences.min_salary == 60000


def test_a_refused_preference_keeps_everything_typed() -> None:
    tab = _tab("/profile/preferences").press(
        "Save", {"min_salary": "lots", "max_distance_miles": "25", "e.g. Azure": "AKS"}
    )
    assert tab.response.status_code == 422
    assert "Minimum salary isn&#39;t a number." in tab.text
    typed = tab.form("Save").fields
    assert (typed["min_salary"], typed["max_distance_miles"]) == ("lots", "25")
    assert "AKS" in typed.values()
    assert _profile() == Profile()
    tab.press("Save", {"min_salary": "70000"})
    prefs = _profile().preferences
    assert (prefs.min_salary, prefs.max_distance_miles) == (70000, 25)
    assert prefs.required_keywords == ("AKS",)


def test_enter_saves_rather_than_removing_the_first_keyword() -> None:
    """Enter presses a form's first button."""
    store.save_profile(Profile(roles=(ACME,), preferences=JobPreferences(desired_titles=("SRE",))))
    for path in ("/profile/preferences", "/profile/skills"):
        tab = _tab(path)
        form = next(f for f in tab.forms if any(b[0].startswith("Remove") for b in f.buttons))
        assert form.buttons[0][1] == "", path


def test_adding_nothing_is_refused_with_the_rest_kept() -> None:
    tab = _tab("/profile/preferences").press("Add", {"min_salary": "70000"})
    assert tab.response.status_code == 422
    assert "Type something to add first." in tab.text
    assert tab.form("Save").fields["min_salary"] == "70000"


def test_a_blank_home_is_refused() -> None:
    tab = _tab("/profile/preferences").press("Save", {"home_location": "  "})
    assert tab.response.status_code == 422
    assert "Home location is needed" in tab.text


def test_an_unknown_home_is_refused_once_there_is_a_limit_to_measure() -> None:
    tab = _tab("/profile/preferences").press("Save", {"home_location": "Titchfield"})
    assert _profile().preferences.home_location == "Titchfield"
    assert "a town this app knows" not in tab.text

    tab.press("Save", {"max_distance_miles": "25"})
    assert tab.response.status_code == 422
    assert "Titchfield isn&#39;t a town this app knows" in tab.text
    assert _profile().preferences.max_distance_miles is None

    tab.press("Save", {"home_location": "Fareham"})
    assert tab.press("Save", {"home_location": "Titchfield"}).response.status_code == 422
    assert _profile().preferences.home_location == "Fareham"


def test_an_unknown_home_already_stored_with_a_limit_is_pointed_out() -> None:
    prefs = JobPreferences(home_location="Titchfield", max_distance_miles=25)
    store.save_profile(Profile(preferences=prefs))
    tab = _tab("/profile/preferences")
    assert "Titchfield isn't a town this app knows" in tab.text
    tab.press("Save", {"min_salary": "70000"})  # it holds up nothing else
    assert _profile().preferences.min_salary == 70000


def test_a_blank_home_already_stored_blocks_no_button() -> None:
    store.save_profile(Profile(preferences=JobPreferences(home_location="")))
    tab = _tab("/profile/preferences")
    # `required` would have the browser refuse every button on the page.
    assert "required" not in tab.text.partition('name="home_location"')[2].partition(">")[0]
    tab.press("Add", {"e.g. Platform Engineer": "SRE"})
    assert _profile().preferences.desired_titles == ("SRE",)
    assert tab.press("Save", {"max_distance_miles": "25"}).response.status_code == 422


def test_an_unknown_work_arrangement_is_refused_not_guessed() -> None:
    tab = _tab("/profile/preferences").press("Save", {"work_arrangement": "sometimes"})
    assert tab.response.status_code == 422


def test_the_contract_type_opens_on_any() -> None:
    page = _tab("/profile/preferences").text
    _, _, after = page.partition('<select id="contract_type"')
    options = re.findall(
        r'<option value="(\w+)" (selected)?>([^<]+)<', after.partition("</select>")[0]
    )
    assert options == [
        ("any", "selected", "Any"),
        ("permanent", "", "Permanent only"),
        ("contract", "", "Contract only"),
    ]


def test_the_contract_type_says_silent_listings_stay() -> None:
    page = " ".join(_tab("/profile/preferences").text.split())
    assert "Listings that don't say are never excluded." in page


def test_a_chosen_contract_type_is_saved() -> None:
    tab = _tab("/profile/preferences").press("Save", {"contract_type": "contract"})
    assert _profile().preferences.contract_type == "contract"
    assert '<option value="contract" selected>' in tab.text


def test_an_unknown_contract_type_is_refused_not_guessed() -> None:
    tab = _tab("/profile/preferences").press("Save", {"contract_type": "sometimes"})
    assert tab.response.status_code == 422
    assert "Pick a contract type from the list." in tab.text
    assert _profile().preferences.contract_type == "any"


def test_a_salary_stored_before_it_was_checked_still_opens_the_page() -> None:
    nan = Profile(preferences=JobPreferences(min_salary=float("nan")))
    store.save_profile(nan, tolerated=["preferences.min_salary: not a non-negative number"])
    tab = _tab("/profile/preferences")
    assert tab.response.status_code == 200
    tab.press("Save", {"min_salary": "70000"})
    assert _profile().preferences.min_salary == 70000


def test_saving_repairs_a_limit_stored_as_text() -> None:
    """The nightly backup alerts until it is."""
    from career.integrity import check_profile

    odd = JobPreferences(min_salary="65000", max_distance_miles="30")  # type: ignore[arg-type]
    store.save_profile(Profile(preferences=odd), tolerated=check_profile(Profile(preferences=odd)))
    _tab("/profile/preferences").press("Save")
    prefs = _profile().preferences
    assert (prefs.min_salary, prefs.max_distance_miles) == (65000, 30)
    assert check_profile(_profile()) == []


def test_a_changed_work_arrangement_is_named_as_the_list_does() -> None:
    stale = _tab("/profile/preferences")
    _tab("/profile/preferences").press("Save", {"work_arrangement": "remote"})
    assert "Work arrangement is now Fully remote only" in stale.press("Save").text


def test_a_changed_contract_type_is_named_as_the_list_does() -> None:
    stale = _tab("/profile/preferences")
    _tab("/profile/preferences").press("Save", {"contract_type": "permanent"})
    assert "Contract type is now Permanent only" in stale.press("Save").text


def test_an_out_of_date_page_counts_as_unsaved_only_with_something_typed() -> None:
    marked = re.compile(r"<form[^>]* data-unsaved")  # what makes the browser ask
    untouched, typed = _tab("/profile/preferences"), _tab("/profile/preferences")
    _tab("/profile/preferences").press("Save", {"min_salary": "70000"})
    assert not marked.search(untouched.press("Save").text)
    assert marked.search(typed.press("Save", {"e.g. Azure": "AKS"}).text)


# --- skills -----------------------------------------------------------------------


def test_adding_one_skill_keeps_one_typed_for_another_role() -> None:
    store.save_profile(Profile(roles=(ACME, GLOBEX)))
    tab = _tab("/profile/skills")
    boxes = [name for f in tab.forms for name in f.fields if name.startswith("add_")]
    tab.press("Add", dict(zip(boxes, ["Zig", "C", "Mentoring"], strict=True)))
    profile = _profile()
    assert [r.skills for r in profile.roles] == [("Go", "C"), ("Rust", "Zig")]
    assert profile.extra_skills == ("Mentoring",)


def test_a_skill_from_a_page_opened_before_a_delete_goes_to_the_right_role() -> None:
    store.save_profile(Profile(roles=(ACME, GLOBEX)))
    stale = _tab("/profile/skills")
    _tab("/profile/roles").press("Yes, delete Engineer at Acme")
    stale.press("Remove Rust")
    assert [(r.company, r.skills) for r in _profile().roles] == [("Globex", ())]


def test_a_skill_for_a_role_deleted_since_is_refused_by_name() -> None:
    store.save_profile(Profile(roles=(ACME,)))
    stale = _tab("/profile/skills")
    box = next(name for f in stale.forms for name in f.fields if name.startswith("add_"))
    _tab("/profile/roles").press("Yes, delete Engineer at Acme")
    stale.press("Add", {box: "Zig"})
    assert stale.response.status_code == 409
    assert "Zig wasn&#39;t added" in stale.text


# --- roles and certifications ------------------------------------------------------


def test_deleting_a_role_takes_that_role_only() -> None:
    store.save_profile(Profile(roles=(ACME, GLOBEX)))
    tab = _tab("/profile/roles").press("Yes, delete Engineer at Acme")
    assert _profile().roles == (GLOBEX,)
    assert "Deleted." in tab.text


def test_deleting_a_certification() -> None:
    one, two = Certification("CKA", "CNCF"), Certification("AZ-104", "Microsoft")
    store.save_profile(Profile(certifications=(one, two)))
    _tab("/profile/certifications").press("Yes, delete CKA")
    assert _profile().certifications == (two,)


def test_a_stale_page_deletes_and_edits_the_entry_it_showed() -> None:
    third = replace(ACME, company="Initech")
    store.save_profile(Profile(roles=(ACME, GLOBEX, third)))
    editing, deleting = _tab("/profile/roles"), _tab("/profile/roles")
    _tab("/profile/roles").press("Yes, delete Engineer at Acme")
    editing.press("Save", {"title": "CTO"}, company="Globex")
    assert [(r.company, r.title) for r in _profile().roles] == [
        ("Globex", "CTO"),
        ("Initech", "Engineer"),
    ]
    deleting.press("Yes, delete Engineer at Initech")
    assert [r.company for r in _profile().roles] == ["Globex"]


def test_pressing_delete_twice_leaves_a_duplicate_alone() -> None:
    store.save_profile(Profile(roles=(ACME, ACME)))
    first, again = _tab("/profile/roles"), _tab("/profile/roles")
    first.press("Yes, delete Engineer at Acme")
    again.press("Yes, delete Engineer at Acme")
    assert _profile().roles == (ACME,)
    assert again.response.status_code == 409
    assert "Nothing was deleted" in again.text


def test_an_edit_to_a_role_changed_since_is_refused_and_kept() -> None:
    store.save_profile(Profile(roles=(ACME,)))
    stale = _tab("/profile/roles")
    _tab("/profile/roles").press("Save", {"title": "Lead"}, company="Acme")
    stale.press("Save", {"description": "A long story"}, company="Acme")
    assert stale.response.status_code == 409
    assert _profile().roles == (replace(ACME, title="Lead"),)
    # Not in the changed role's own form, where saving would overwrite it.
    assert stale.form("Add role").fields["description"] == "A long story"
    assert stale.form("Save").fields["description"] == ""


def test_saving_an_edit_twice_is_not_an_error() -> None:
    cert = Certification("CKA", "CNCF")
    store.save_profile(Profile(roles=(ACME,), certifications=(cert,)))
    for path, typed in (
        ("/profile/roles", {"title": "Lead"}),
        ("/profile/certifications", {"name": "CKAD"}),
    ):
        first, again = _tab(path), _tab(path)
        first.press("Save", typed)
        assert again.press("Save", typed).response.status_code == 200


def test_an_edit_to_a_certification_deleted_since_is_refused_and_kept() -> None:
    store.save_profile(Profile(certifications=(Certification("CKA", "CNCF"),)))
    stale = _tab("/profile/certifications")
    _tab("/profile/certifications").press("Yes, delete CKA")
    stale.press("Save", {"credential_id": "X-1"})
    assert stale.response.status_code == 409
    assert stale.form("Add certification").fields["credential_id"] == "X-1"
    assert _profile().certifications == ()


def test_a_role_with_bad_dates_comes_back_open_and_filled_in() -> None:
    store.save_profile(Profile(roles=(ACME, GLOBEX)))
    tab = _tab("/profile/roles").press(
        "Save", {"title": "Lead", "ended": "2019-01-01"}, company="Acme"
    )
    assert tab.response.status_code == 422
    assert "A role can&#39;t end before it starts." in tab.text
    assert "<details open>" in tab.text
    assert tab.form("Save", company="Acme").fields["title"] == "Lead"
    assert tab.form("Save", company="Globex").fields["title"] == "Architect"
    assert tab.form("Add role").fields["title"] == ""


@pytest.mark.parametrize(
    ("path", "button", "typed", "message"),
    [
        ("/profile/roles", "Add role", {"company": " ", "title": "x"}, "Company is needed."),
        ("/profile/roles", "Add role", {"company": "x", "title": " "}, "Title is needed."),
        ("/profile/certifications", "Add certification", {"name": " "}, "Name is needed."),
        (
            "/profile/roles",
            "Add role",
            {"company": "x", "title": "x", "started": "0026-01-01"},
            "Check the year in Started.",
        ),
    ],
)
def test_a_blank_name_or_an_unlikely_year_is_refused(path, button, typed, message) -> None:
    tab = _tab(path).press(button, {"started": "2020-01-01", **typed})
    assert tab.response.status_code == 422
    assert message in tab.text
    assert _profile() == Profile()


def test_a_blank_name_already_stored_still_loads_and_can_be_deleted() -> None:
    store.save_profile(Profile(certifications=(Certification(" ", ""),)))
    _tab("/profile/certifications").press("Yes, delete this certification")
    assert _profile().certifications == ()


# --- job status ---------------------------------------------------------------------


def test_a_job_card_says_its_contract_type_when_known() -> None:
    words = {"1": "Permanent role.", "2": "6 month contract.", "3": "Permanent or contract."}
    listings = [_listing(n, description=said) for n, said in words.items()]
    store.save_jobs(JobsDocument(listings=(*listings, _listing("4"))))
    chips = re.findall(r'<span class="chip">([^<]*)</span>', _tab("/jobs").text)
    assert [c for c in chips if c != "Southampton"] == [
        "Permanent",
        "Contract",
        "Permanent or contract",
    ]


def test_a_job_whose_id_has_a_slash_can_be_moved_and_put_back() -> None:
    awkward = "a/b?c=d&e #%2F=="
    store.save_jobs(JobsDocument(listings=(_listing(awkward), _listing("2"))))
    tab = _tab("/jobs").press("Applied", external_id=awkward)
    assert (_status(awkward), _status("2")) == ("applied", "new")
    assert tab.response.url.params["status_filter"] == "new"
    assert "Platform Engineer at Acme moved to" in tab.text
    tab.press("Undo")
    assert _status(awkward) == "new"


def test_moving_a_job_keeps_the_tab_and_filters() -> None:
    excluded = _listing(match_reasons=("excluded: no",))
    store.save_jobs(JobsDocument(listings=(excluded, _listing("2", status="reviewed"))))
    tab = _tab("/jobs?show_excluded=true").press("Dismiss", external_id="1")
    assert tab.response.url.params["show_excluded"] == "true"
    tab.open("/jobs?status_filter=reviewed").press("Back to New", external_id="2")
    assert _status("2") == "new"
    assert tab.response.url.params["status_filter"] == "reviewed"


def test_pressing_a_status_twice_still_offers_undo() -> None:
    store.save_jobs(JobsDocument(listings=(_listing(),)))
    first, again = _tab("/jobs"), _tab("/jobs")
    first.press("Applied")
    again.press("Applied").press("Undo")
    assert _status() == "new"


def test_a_moved_job_with_no_company_reads_properly() -> None:
    store.save_jobs(JobsDocument(listings=(_listing(company=""),)))
    assert "Platform Engineer moved to" in _tab("/jobs").press("Applied").text


def test_an_undo_from_an_old_page_does_not_overwrite_a_newer_status() -> None:
    store.save_jobs(JobsDocument(listings=(_listing(),)))
    old = _tab("/jobs").press("Reviewed")
    _tab("/jobs?status_filter=reviewed").press("Applied")
    old.press("Undo")
    assert old.response.status_code == 409
    assert "moved to Applied since" in old.text
    assert _status() == "applied"


def test_pressing_undo_twice_is_not_an_error() -> None:
    store.save_jobs(JobsDocument(listings=(_listing(),)))
    first = _tab("/jobs").press("Applied")
    again = _tab(str(first.response.url))
    first.press("Undo")
    assert again.press("Undo").response.status_code == 200
    assert _status() == "new"


def test_moving_a_job_that_has_gone_says_so() -> None:
    store.save_jobs(JobsDocument(listings=(_listing(),)))
    tab = _tab("/jobs")
    store.save_jobs(JobsDocument())
    assert tab.press("Applied").response.status_code == 409
    assert "no longer in the list" in tab.text


def test_an_unknown_job_status_is_refused_not_guessed() -> None:
    store.save_jobs(JobsDocument(listings=(_listing(),)))
    response = _signed_in().post(
        "/jobs/status", data={"source": "google", "external_id": "1", "new_status": "maybe"}
    )
    assert response.status_code == 422
    assert _status() == "new"


# --- the job list follows the profile --------------------------------------------------


def test_new_preferences_and_skills_rescore_the_stored_jobs() -> None:
    store.save_jobs(JobsDocument(listings=(_listing(),)))
    tab = _tab("/profile/preferences").press("Save", {"e.g. Acme": "Acme"})
    assert "skip Acme" in store.load_jobs()[0].listings[0].match_reasons[0]
    tab.press("Remove Acme")
    tab.open("/profile/skills").press("Add", {"add_extra": "Terraform"})
    assert store.load_jobs()[0].listings[0].match_score == 40


def test_deleting_a_role_rescores_without_its_skills() -> None:
    store.save_profile(Profile(roles=(replace(ACME, skills=("Terraform",)),)))
    store.save_jobs(JobsDocument(listings=(_listing(match_score=40.0),)))
    _tab("/profile/roles").press("Yes, delete Engineer at Acme")
    assert store.load_jobs()[0].listings[0].match_score == 0


def test_preferences_stay_saved_when_the_jobs_cannot_be_rescored(monkeypatch) -> None:
    def down(change) -> None:
        raise store.ConflictError("jobs.json")

    monkeypatch.setattr(store, "update_jobs", down)
    tab = _tab("/profile/preferences").press("Save", {"min_salary": "70000"})
    assert _profile().preferences.min_salary == 70000
    assert "Saved, but the job list" in tab.text


# --- nothing is a page of JSON ----------------------------------------------------------


def test_an_unknown_address_is_a_page_with_a_way_back() -> None:
    tab = _tab("/profile/nonsense")
    assert tab.response.status_code == 404
    assert "There is no page at this address." in tab.text
    assert "Back to Profile" in tab.text


def test_a_script_still_gets_json() -> None:
    assert _signed_in().get("/nonsense").json() == {"detail": "Not Found"}


def test_a_bad_query_is_a_page_in_a_browser_and_json_to_a_script() -> None:
    tab = _tab("/jobs?show_excluded=perhaps")
    assert tab.response.status_code == 422
    assert "That address can&#39;t be opened." in tab.text
    assert "detail" in _signed_in().get("/jobs?show_excluded=perhaps").json()


def test_reopening_a_forms_own_address_goes_to_its_page() -> None:
    assert _tab("/profile/roles/abc").response.url.path == "/profile/roles"
    assert _tab("/jobs/status").response.url.path == "/jobs"


def test_a_signed_out_visitor_is_not_shown_the_release(monkeypatch) -> None:
    from .test_api import _client

    monkeypatch.setenv("IMAGE_TAG", "v9.9.9")
    tab = Browser(_client()).open("/nonsense")
    assert tab.response.status_code == 404
    assert "v9.9.9" not in tab.text


def test_a_save_that_lost_its_race_twice_gives_back_what_was_typed(monkeypatch) -> None:
    tab = _tab("/profile/roles")

    def conflict(change) -> None:
        raise store.ConflictError("profile.json")

    monkeypatch.setattr(store, "update_profile", conflict)
    tab.press("Add role", {"company": "Acme", "title": "Lead", "started": "2020-01-01"})
    assert tab.response.status_code == 409
    assert "so this was not saved" in tab.text
    assert tab.form("Add role").fields["title"] == "Lead"


@pytest.mark.parametrize("button", ["Save", "Yes, delete Engineer at Acme"])
def test_a_lost_race_over_one_role_still_says_so_and_keeps_the_text(monkeypatch, button) -> None:
    """The write that won changed the very role, so its form is gone."""
    store.save_profile(Profile(roles=(ACME,)))
    tab = _tab("/profile/roles")

    def beaten(change) -> None:
        store.save_profile(Profile(roles=(replace(ACME, title="Lead"),)))
        raise store.ConflictError("profile.json")

    monkeypatch.setattr(store, "update_profile", beaten)
    tab.press(
        button, {"description": "A long story"}, **({"company": "Acme"} if button == "Save" else {})
    )
    assert tab.response.status_code == 409
    assert 'role="alert"' in tab.text
    if button == "Save":
        assert tab.form("Add role").fields["description"] == "A long story"


def test_odd_stored_preferences_do_not_take_down_the_other_pages() -> None:
    import json
    import pathlib

    from career.settings import settings

    store.save_jobs(JobsDocument(listings=(_listing(salary_max=60000.0),)))
    for name, value in (
        ("min_salary", "65000"),
        ("max_distance_miles", "30"),
        ("home_location", None),
    ):
        stored = Profile(preferences=JobPreferences(max_distance_miles=30)).to_dict()
        stored["preferences"][name] = value
        pathlib.Path(settings().local_profile_path).write_text(json.dumps(stored))
        for path in ("/", "/jobs"):
            assert _tab(path).response.status_code == 200, (name, path)
        # And nothing is rewritten that nobody typed.
        _tab("/profile/skills").press("Add", {"add_extra": "Go"})
        assert getattr(_profile().preferences, name) == value


def test_a_null_stored_name_is_an_empty_box_not_the_word_none() -> None:
    store.save_profile(Profile(roles=(replace(ACME, title=None),)))  # type: ignore[arg-type]
    tab = _tab("/profile/roles")
    assert tab.form("Save").fields["title"] == ""
    assert "None" not in tab.text
