"""Adverts as UK boards word them, and a whole visit that changes the contract type."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import httpx
import pytest
import respx

from career import settings as settings_module
from career import store
from career.contract import contract_type
from career.matching import is_excluded, score_all
from career.model import JobListing, JobPreferences, JobsDocument, Profile
from career.pipeline import run_pipeline
from career.sources import google

from .browser import Browser
from .test_api import _signed_in

TITLE = "Platform Engineer"


def _job(description: str, title: str = TITLE, job_id: str = "1", **extensions: str) -> JobListing:
    return JobListing(
        source="google",
        external_id=job_id,
        title=title,
        company="Acme",
        location="Southampton",
        url="",
        description=description,
        posted_date=None,
        fetched_at=datetime.now(UTC),
        raw_payload={"detected_extensions": extensions},
    )


def _hidden(job: JobListing, wanted: str) -> bool:
    preferences = JobPreferences(desired_titles=(TITLE,), contract_type=wanted)
    (scored,) = score_all((job,), Profile(preferences=preferences))
    return is_excluded(scored)


@pytest.mark.parametrize(
    "description",
    [
        "6 month initial contract, £550 per day, Inside IR35. Our client needs Azure and AKS.",
        "Rate: £500-£600 per day outside IR35\nDuration: 6 months\nLocation: Reading",
        "This is a 12 month fixed term contract covering maternity leave. Pension and bonus.",
        "Contract position. You will support our permanent team of engineers.",
        "Initial 6 month contract. This is not a permanent role.",
        "Fixed-term contract to 31 March 2028, with the possibility of becoming permanent.",
        "6 month contract, £500 a day. Hays acts as an employment agency for permanent "
        "recruitment and employment business for the supply of temporary workers.",
    ],
)
def test_a_contract_advert_is_hidden_by_permanent_only(description: str) -> None:
    assert contract_type(_job(description)) == "contract"
    assert _hidden(_job(description), "permanent")
    assert not _hidden(_job(description), "contract")


@pytest.mark.parametrize(
    "description",
    [
        "Job Type: Full-time, Permanent\nPay: £65,000-£75,000 per year",
        "You will be offered a permanent contract after you pass six months' probation.",
        "Permanent role paying up to £80k. You will manage contractors and supplier contracts.",
        "Permanent position. No contractors or agencies please.",
        "This permanent role includes contract management and a 3 month notice period.",
    ],
)
def test_a_permanent_advert_is_hidden_by_contract_only(description: str) -> None:
    assert contract_type(_job(description)) == "permanent"
    assert _hidden(_job(description), "contract")
    assert not _hidden(_job(description), "permanent")


@pytest.mark.parametrize(
    "description",
    [
        "An offer is subject to a contract of employment and references.",
        "Contract hours: 37.5 per week. Six month probation period.",
        "You'll write smart contracts, and contract tests with Pact.",
        "We recently won a five year contract with the NHS.",
        "You must have the permanent right to work in the UK.",
        "We deploy 50 times a day and process 2 million payments per day.",
    ],
)
def test_an_advert_that_does_not_say_is_never_hidden(description: str) -> None:
    assert contract_type(_job(description)) is None
    assert not _hidden(_job(description), "permanent")
    assert not _hidden(_job(description), "contract")


@pytest.mark.parametrize(
    "description",
    [
        "We have been awarded a 24 month contract to modernise the Home Office's platform.",
        "You'll join the team that delivers a 12 month contract for the NHS.",
        "Our customers sign a 24 month contract for broadband, and you'll run that platform.",
        "You'll look after supplier support, e.g. a 12 month contract with Datadog.",
        "You'll build the payroll platform, including day rate calculations.",
    ],
)
def test_the_employers_own_contracts_do_not_hide_a_job_from_permanent_only(
    description: str,
) -> None:
    assert not _hidden(_job(description), "permanent")


@pytest.mark.parametrize(
    ("title", "description"),
    [
        ("Contract Lifecycle Software Engineer", ""),
        ("Contract Automation Developer", ""),
        (TITLE, "It is a contract automation platform used by 300 law firms. Salary £75k."),
        (TITLE, "Each tenant on a 12 month contract can book repairs in our app."),
        (TITLE, "People on a fixed term contract use our mortgage app. Salary £70k."),
        (TITLE, "Join the team behind the UK's largest freelance job board. Salary £70k."),
    ],
)
def test_what_the_product_does_is_not_the_jobs_own_contract_type(
    title: str, description: str
) -> None:
    assert contract_type(_job(description, title)) != "contract"


@pytest.mark.parametrize(
    "description",
    [
        "Contract Type: Permanent\nYou'll run a 36 month contract with a key client.",
        "Permanent role, helping us deliver a 12 month contract with the MOD.",
        "Permanent role. You will manage a team of contractors on a day rate.",
        "Permanent role. We cannot consider fixed term or contract.",
    ],
)
def test_a_permanent_job_at_a_contracting_firm_is_hidden_by_contract_only(
    description: str,
) -> None:
    assert _hidden(_job(description), "contract")


@pytest.mark.parametrize(
    ("title", "description"),
    [
        ("Azure Platform Engineer Contractor", ""),
        ("Platform Engineer - £550 per day", ""),
        (TITLE, "Employment Type: Contractor"),
        (TITLE, "Contract Length \u2013 6 months"),
        (TITLE, "Initial contract of 6 months, likely to extend."),
        (TITLE, "£500 - £550 per day via umbrella. Start ASAP."),
        (TITLE, "This role is a contract, initially for 6 months."),
    ],
)
def test_other_ways_of_saying_contract_are_hidden_by_permanent_only(
    title: str, description: str
) -> None:
    assert _hidden(_job(description, title), "permanent")


@pytest.mark.parametrize("description", ["The role is permanent.", "Status: Permanent"])
def test_other_ways_of_saying_permanent_are_hidden_by_contract_only(description: str) -> None:
    assert _hidden(_job(description), "contract")


def test_changing_the_contract_type_changes_the_jobs_page_and_changes_back() -> None:
    store.save_profile(Profile(preferences=JobPreferences(desired_titles=(TITLE,))))
    jobs = (
        _job("A 6 month contract.", f"{TITLE} one", "1"),
        _job("A permanent role.", f"{TITLE} two", "2"),
        _job("Azure.", f"{TITLE} three", "3"),
        _job("Permanent or contract considered.", f"{TITLE} four", "4"),
    )
    store.save_jobs(JobsDocument(listings=jobs))
    client = _signed_in()

    def visible(wanted: str) -> set[str]:
        tab = Browser(client).open("/profile/preferences")
        tab.press("Save", {"contract_type": wanted})
        assert tab.response.status_code == 200
        page = Browser(client).open("/jobs").text
        shown = {job.external_id for job in store.load_jobs()[0].listings if not is_excluded(job)}
        assert {j.external_id for j in jobs if j.title in page} >= shown
        return shown

    assert visible("permanent") == {"2", "3", "4"}
    assert visible("contract") == {"1", "3", "4"}
    assert visible("any") == {"1", "2", "3", "4"}


def test_saving_something_else_keeps_the_contract_type() -> None:
    client = _signed_in()
    Browser(client).open("/profile/preferences").press("Save", {"contract_type": "contract"})
    Browser(client).open("/profile/preferences").press("Save", {"min_salary": "50000"})
    preferences = store.load_profile()[0].preferences
    assert (preferences.contract_type, preferences.min_salary) == ("contract", 50000)


def test_an_old_profile_loads_as_any() -> None:
    old = Profile(preferences=JobPreferences(desired_titles=(TITLE,))).to_dict()
    del old["preferences"]["contract_type"]
    assert Profile.from_json(json.dumps(old)).preferences.contract_type == "any"


@respx.mock
def test_contract_only_keeps_day_rate_jobs_and_spends_no_more(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("SERPAPI_API_KEY", "key")
    settings_module.optional_secret.cache_clear()
    respx.get(google.ACCOUNT_URL).mock(
        return_value=httpx.Response(200, json={"this_month_usage": 0, "total_searches_left": 250})
    )
    respx.get(google.LOCATIONS_URL).mock(return_value=httpx.Response(200, json=[]))
    result = {
        "job_id": "day",
        "title": TITLE,
        "company_name": "Acme",
        "location": "Southampton, UK",
        "description": "Azure and AKS.",
        "detected_extensions": {"schedule_type": "Contractor", "salary": "£550 a day"},
    }
    search = respx.get(google.SEARCH_URL).mock(
        return_value=httpx.Response(200, json={"jobs_results": [result]})
    )
    spent = []
    for wanted in ("any", "contract"):
        before = search.call_count
        store.save_profile(
            Profile(
                preferences=JobPreferences(
                    desired_titles=(TITLE,), contract_type=wanted, min_salary=60000
                )
            )
        )
        (job,) = run_pipeline(with_guidance=False).listings
        assert not is_excluded(job)
        spent.append(search.call_count - before)
    assert spent[0] == spent[1]
