"""What a form posts: reading it, refusing it, and giving it back.

**A value that would record something wrong is refused, never guessed at.** The
checks live here, at the form, and not in `model.py`: a document stored before
a check existed must still load.

A refusal raises `InvalidInput`. A browser gets the page the form was on, with
the reason beside the form and everything typed still in it
(`routes.refused_page`), which is what `form_at` is for in a template. Nothing
here needs JavaScript. Shaped after jay-withers/finances' `api/forms.py`.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date
from typing import Annotated, Any

from fastapi import Depends, Request, status

from ..distance import find_known_place
from ..model import WORK_ARRANGEMENTS, Certification, JobPreferences, Role


class InvalidInput(Exception):
    """A form value refused before anything was written. Handled in
    main.create_app.

    `part` says which part of a long form the message belongs beside. `form` is
    the action of the form to give it back on, when that isn't the one posted;
    "" is the top of the page, for when there is none.
    """

    def __init__(
        self,
        message: str,
        status_code: int = status.HTTP_422_UNPROCESSABLE_CONTENT,
        *,
        part: str = "",
        form: str | None = None,
    ):
        super().__init__(message)
        self.status_code = status_code
        self.part = part
        self.form = form


async def posted(request: Request) -> dict[str, str]:
    """Every field posted. Starlette keeps it, so a refusal can read it again
    after the route has. Not `Form()` parameters, which can't tell a box left
    blank from one that wasn't on the form."""
    return {name: str(value) for name, value in (await request.form()).items()}


Posted = Annotated[dict[str, str], Depends(posted)]


# --- reading one value --------------------------------------------------------


def _needed(form: Mapping[str, str], name: str, label: str) -> str:
    """Text that can't be blank. `required` in the page lets spaces through."""
    text = form.get(name, "").strip()
    if not text:
        raise InvalidInput(f"{label} is needed.")
    return text


def _text(form: Mapping[str, str], name: str) -> str:
    return form.get(name, "").strip()


# A year typed as 26 arrives as 0026.
FIRST_YEAR = 1900
LAST_YEAR = 2100


def _date(form: Mapping[str, str], name: str, label: str) -> date | None:
    """A date, None when blank."""
    raw = _text(form, name)
    if not raw:
        return None
    try:
        value = date.fromisoformat(raw)
    except ValueError as exc:
        raise InvalidInput(f"{label} isn't a date (YYYY-MM-DD).") from exc
    if not FIRST_YEAR <= value.year <= LAST_YEAR:
        raise InvalidInput(f"Check the year in {label}.")
    return value


def _number(raw: str, label: str) -> float | None:
    """A non-negative number, None when blank. `float` alone accepts "nan" and
    "inf"."""
    if not raw.strip():
        return None
    try:
        number = float(raw)
    except ValueError as exc:
        raise InvalidInput(f"{label} isn't a number.") from exc
    if not math.isfinite(number) or number < 0:
        raise InvalidInput(f"{label} must be zero or more.")
    return number


# --- reading a whole form --------------------------------------------------------


def role(form: Mapping[str, str]) -> Role:
    """A role without its skills, which are edited on the skills page."""
    company, title = _needed(form, "company", "Company"), _needed(form, "title", "Title")
    started, ended = _date(form, "started", "Started"), _date(form, "ended", "Ended")
    if started is None:
        raise InvalidInput("Started is required.")
    if ended is not None and ended < started:
        raise InvalidInput("A role can't end before it starts.")
    return Role(
        company=company,
        title=title,
        started=started,
        ended=ended,
        location=_text(form, "location"),
        employment_type=_text(form, "employment_type"),
        description=_text(form, "description"),
    )


def certification(form: Mapping[str, str]) -> Certification:
    name = _needed(form, "name", "Name")
    issued, expires = _date(form, "issued", "Issued"), _date(form, "expires", "Expires")
    if issued is not None and expires is not None and expires < issued:
        raise InvalidInput("A certification can't expire before it was issued.")
    return Certification(
        name=name,
        issuing_org=_text(form, "issuing_org"),
        issued=issued,
        expires=expires,
        credential_id=_text(form, "credential_id"),
        credential_url=_text(form, "credential_url"),
    )


def tags(form: Mapping[str, str], kind: str, stored: tuple[str, ...]) -> tuple[str, ...]:
    """One tag list as the form leaves it: less the tag whose remove button was pressed,
    plus whatever is typed in its box, whichever button was pressed.

    Entries are edited one at a time rather than as a comma-separated field, so
    one can contain a comma. See _tags.html.
    """
    removed_from, _, removed = form.get("remove", "").partition(" ")
    if removed_from == kind:
        stored = tuple(t for t in stored if t != removed)
    tag = _text(form, f"add_{kind}")
    if form.get("add") == kind and not tag:
        raise InvalidInput("Type something to add first.", part=kind)
    if not tag or tag.lower() in {t.lower() for t in stored}:
        return stored
    return (*stored, tag)


# The names the preferences form gives its tag lists, mapped to the fields.
PREFERENCE_TAGS = {
    "title-keywords": "desired_titles",
    "description-keywords": "required_keywords",
    "locations": "desired_locations",
    "excluded-companies": "excluded_companies",
}


def preferences(form: Mapping[str, str], stored: JobPreferences) -> JobPreferences:
    """`stored`, with what was typed on the preferences page.

    The page is one form, so that no button can drop what was typed beside
    another. That would let a page left open put back everything another tab
    had changed, so it carries the values it was opened with (`was_<name>`),
    and only what differs from them counts as typed.
    """

    def typed(name: str) -> str | None:
        value = form.get(name)
        return None if value == form.get(f"was_{name}") else value

    changes: dict[str, Any] = {
        name: tags(form, kind, getattr(stored, name)) for kind, name in PREFERENCE_TAGS.items()
    }
    if (arrangement := typed("work_arrangement")) is not None:
        if arrangement not in WORK_ARRANGEMENTS:
            raise InvalidInput("Pick a work arrangement from the list.")
        changes["work_arrangement"] = arrangement
    if (salary := typed("min_salary")) is not None:
        changes["min_salary"] = _number(salary, "Minimum salary")
    if (distance := typed("max_distance_miles")) is not None:
        changes["max_distance_miles"] = _number(distance, "Maximum distance")
    if typed("home_location") is not None:
        changes["home_location"] = _needed(form, "home_location", "Home location")

    updated = replace(stored, **changes)
    # An unknown home would quietly switch the distance limit off. One already
    # stored only matters here when a limit is being set: the page points it
    # out, and it shouldn't hold up every other change.
    if (
        "home_location" in changes or changes.get("max_distance_miles") is not None
    ) and find_known_place(updated.home_location) is None:
        raise InvalidInput(
            f"{updated.home_location} isn't a town this app knows, so it can't measure "
            "distances from it. Use the nearest town it does know.",
            part="home",
        )
    return updated


# --- which entry a form is for ------------------------------------------------------


def marks(entries: Sequence[Role | Certification]) -> list[str]:
    """What each entry's forms are addressed by: a digest of what it says.

    A position would go wrong the moment an earlier entry was deleted, and a
    page left open would then edit or delete the wrong one. An entry changed or
    deleted since answers to no mark instead. Skills are left out: they are
    edited on their own page, which shouldn't make this one stale. An entry with
    an exact double is only known by its place, so its mark covers the whole
    list, and pressing delete twice can't take both.
    """
    said = [
        json.dumps({k: v for k, v in entry.to_dict().items() if k != "skills"}) for entry in entries
    ]
    return [
        hashlib.sha256(
            (text if said.count(text) == 1 else json.dumps([i, said])).encode()
        ).hexdigest()[:16]
        for i, text in enumerate(said)
    ]


def newest_first[E: (Role, Certification)](entries: Sequence[E]) -> list[tuple[str, E]]:
    """Each entry with its mark, in the order the profile's pages list them."""
    return list(zip(marks(entries), entries, strict=True))[::-1]


def position(entries: Sequence[Role | Certification], mark: str) -> int | None:
    """Where the entry with that mark is now, or None if it isn't there."""
    known = marks(entries)
    return known.index(mark) if mark in known else None


# --- giving a refused form back -----------------------------------------------


@dataclass(frozen=True)
class FormState:
    """One form on a page: as stored, or as it was typed when it was refused."""

    error: str = ""
    part: str = ""
    posted: Mapping[str, str] | None = None

    def value(self, name: str, stored: object = "") -> object:
        return stored if self.posted is None else self.posted.get(name, "")


@dataclass(frozen=True)
class Refusal:
    """A refused post, for the page being shown again."""

    action: str
    state: FormState


def form_at(request: Request, action: str) -> FormState:
    """The state of the form posting to `action`. A template global."""
    refusal: Refusal | None = getattr(request.state, "refusal", None)
    return refusal.state if refusal and refusal.action == action else FormState()
