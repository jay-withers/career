"""What a listing says about being permanent or contract, and what only looks like it."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

from career.contract import contract_type
from career.model import JobListing


def _listing(title: str = "", description: str = "", **raw_payload: Any) -> JobListing:
    return JobListing(
        source="test",
        external_id="1",
        title=title or "Platform Engineer",
        company="Acme",
        location="",
        url="",
        description=description,
        posted_date=None,
        fetched_at=datetime(2026, 1, 1, tzinfo=UTC),
        raw_payload=raw_payload,
    )


def _google(schedule_type: str | None, title: str = "", description: str = "") -> JobListing:
    return _listing(title, description, detected_extensions={"schedule_type": schedule_type})


@pytest.mark.parametrize(
    ("schedule_type", "expected"),
    [
        ("Contractor", "contract"),
        ("Full-time and Contractor", "contract"),
        ("Temp work", "contract"),
        ("Permanent", "permanent"),
        ("Full-time", None),
        ("Part-time", None),
        (None, None),
    ],
)
def test_googles_schedule_type_says_it(schedule_type: str | None, expected: str | None) -> None:
    assert contract_type(_google(schedule_type)) == expected


@pytest.mark.parametrize(
    "description",
    [
        "This is a 6 month contract in Southampton.",
        "6-month initial contract, likely to extend.",
        "A 3-6 month rolling contract.",
        "Twelve months fixed term contract.",
        "Contract: 6 months, hybrid.",
        "Contract length: 12 months",
        "We have a contract role for a DevOps engineer.",
        "Offered on a contract basis.",
        "Day rate: £500.",
        "A competitive daily rate.",
        "£500 a day, Outside IR35.",
        "Inside of IR35",
        "IR35 status: Inside",
        "A fixed\u2011term post until March.",
        "12 months FTC.",
        "A temporary role covering leave.",
        "Job Type: Contract",
        "Job Types: Full-time, Contract",
        "Contract type: Temporary",
        "**Contract Type:** Contract",
        "Contract Type - Contract",
        "Contract type\nContract\nHours\n37.5",
        "A 6 month contract with the possibility of a permanent role.",
        "Temporary position that could lead to a permanent job.",
    ],
)
def test_clear_contract_phrases(description: str) -> None:
    assert contract_type(_listing(description=description)) == "contract"


@pytest.mark.parametrize(
    "description",
    [
        "This is a permanent role.",
        "Permanent, full-time.",
        "Full time permanent, 37.5 hours.",
        "You'll get a permanent contract.",
        "A permanent contract role.",
        "Permanent employment contract.",
        "Offered on a permanent basis.",
        "Job Types: Full-time, Permanent",
        "Contract type: Permanent",
        "Contract: Permanent",
        "**Contract Type:** Permanent",
        "Position: Permanent",
        "£80,000\nPermanent\nHybrid",
        "Southampton | Perm | £80k",
    ],
)
def test_clear_permanent_phrases(description: str) -> None:
    assert contract_type(_listing(description=description)) == "permanent"


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("DevOps Engineer (Contract)", "contract"),
        ("DevOps Engineer - Contract", "contract"),
        ("DevOps Engineer \u2013 Contract \u2013 Remote", "contract"),
        ("DevOps Engineer | Contract | Outside IR35", "contract"),
        ("DevOps Engineer (Contract, Remote)", "contract"),
        ("Contract - DevOps Engineer", "contract"),
        ("Contract DevOps Engineer", "contract"),
        ("Contract Senior Site Reliability Engineer", "contract"),
        ("DevOps Engineer Contract", "contract"),
        ("DevOps Contractor", "contract"),
        ("DevOps Engineer 12 month FTC", "contract"),
        ("DevOps Engineer (Maternity Cover)", "contract"),
        ("DevOps Engineer (Permanent)", "permanent"),
        ("Permanent DevOps Engineer", "permanent"),
        ("DevOps Engineer - Perm", "permanent"),
        ("Contract Manager", None),
        ("Contracts Engineer", None),
        ("Contract Management Engineer", None),
        ("Contract Testing Engineer", None),
        ("Smart Contract Engineer", None),
        ("Engineer (Sub-Contract)", None),
        ("Permanent Way Engineer", None),
        ("Permanent Recruitment Consultant", None),
    ],
)
def test_a_title_that_says_it(title: str, expected: str | None) -> None:
    assert contract_type(_listing(title)) == expected


@pytest.mark.parametrize(
    "listing",
    [
        _listing(description="Permanent or contract, whichever suits you."),
        _listing(description="Contract or permanent."),
        _listing(description="Open to perm/contract."),
        _listing(description="Permanent or fixed-term contract."),
        _listing(description="Temp to perm."),
        _listing(description="Job Types: Permanent, Contract"),
        _listing(description="A permanent role. A contract role is also available."),
        _listing("DevOps Engineer (Permanent or Contract)"),
        _listing("DevOps Engineer (Contract)", "Permanent or contract."),
        _google("Contractor", description="Permanent or contract."),
    ],
)
def test_a_listing_offering_either_is_both(listing: JobListing) -> None:
    assert contract_type(listing) == "both"


@pytest.mark.parametrize(
    ("description", "expected"),
    [
        ("This is a permanent role, not a contract role.", "permanent"),
        ("Permanent role. Not suitable for contractors, no day rate.", "permanent"),
        ("6 month contract. This is not a permanent role.", "contract"),
        ("A non-permanent role.", None),
    ],
)
def test_what_a_listing_says_it_is_not(description: str, expected: str | None) -> None:
    assert contract_type(_listing(description=description)) == expected


@pytest.mark.parametrize(
    "description",
    [
        "Experience of contract management.",
        "A contract management role.",
        "Look after supplier contracts.",
        "Lead contract negotiation with vendors.",
        "You'll be given a contract of employment.",
        "Your employment contract, 3 months probation.",
        "Contract: 3 months probation, then a pay review.",
        "Write smart contracts.",
        "A smart contract role.",
        "Consumer-driven contract testing with Pact.",
        "We recruit for permanent and contract roles.",
        "We place people in permanent or contract roles.",
        "Acting as an employment agency for permanent recruitment and an employment "
        "business for the supply of temporary workers.",
        "Work alongside permanent staff and contractors.",
        "We support people with a temporary or permanent disability.",
        "Hybrid, permanent, contract negotiation experience useful.",
        "You will support fixed-term and permanent staff.",
        "Job type: contract management.",
        "Fixed term deposits and mortgages.",
        "Complaints to the FTC.",
        "Make a permanent difference.",
        "Full-time, 37.5 hours.",
        "",
    ],
)
def test_words_that_only_look_like_it_say_nothing(description: str) -> None:
    assert contract_type(_listing(description=description)) is None


def test_googles_salary_by_the_day_is_a_contract_unless_the_listing_says_otherwise() -> None:
    def paid(salary: str, description: str = "") -> JobListing:
        extensions = {"schedule_type": "Full-time", "salary": salary}
        return _listing(description=description, detected_extensions=extensions)

    assert contract_type(paid("£450\u2013£500 a day")) == "contract"
    assert contract_type(paid("£70K\u2013£90K a year")) is None
    assert contract_type(paid("£450 a day", "A permanent role.")) == "permanent"
