"""Every page. POST handlers redirect, so a reload doesn't resubmit."""

from __future__ import annotations

import logging
import os
import pathlib
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, date, datetime
from typing import Any
from urllib.parse import urlencode

from appkit import csrf
from appkit import manifest as app_manifest
from appkit.microsoftsignin import CALLBACK_PATH, Refusal
from fastapi import APIRouter, Form, Request, status
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.templating import Jinja2Templates

from .. import store
from ..distance import UK_PLACES
from ..integrity import LISTING_STATUSES
from ..links import web_link
from ..matching import breakdown, is_excluded
from ..matching import work_arrangement as listing_work_arrangement
from ..model import JobsDocument, Profile
from ..pipeline import rescore, run_pipeline
from ..settings import settings
from . import deps, forms
from .forms import InvalidInput, Posted

logger = logging.getLogger(__name__)

PACKAGE_DIR = pathlib.Path(__file__).resolve().parent.parent
TEMPLATE_DIR = PACKAGE_DIR / "templates"
STATIC_DIR = PACKAGE_DIR / "static"

templates = Jinja2Templates(directory=str(TEMPLATE_DIR))
templates.env.globals["csrf_token"] = csrf.token
templates.env.globals["app_version"] = lambda: os.environ.get("IMAGE_TAG", "").strip()
templates.env.filters["work_arrangement"] = listing_work_arrangement


def utc_time(moment: datetime, fmt: str = "%-d %b %Y, %H:%M") -> str:
    """`moment` in UTC, labelled so."""
    return f"{moment.astimezone(UTC).strftime(fmt)} UTC"


templates.env.filters["utc_time"] = utc_time
templates.env.filters["days_left"] = lambda day: (day - date.today()).days
templates.env.filters["web_link"] = web_link
# Against the profile as it is now; _job.html flags a stale stored score.
templates.env.globals["score_breakdown"] = breakdown

templates.env.globals["form_at"] = forms.form_at
templates.env.globals["named"] = forms.named
# A null stored by hand is a blank, not the word "None" in a box to be saved.
templates.env.finalize = lambda value: "" if value is None else value

public = APIRouter()
router = APIRouter()

NOTICES = {
    "saved": "Saved.",
    "deleted": "Deleted.",
    "not-rescored": "Saved, but the job list couldn't be scored again, so it may still show the "
    "old scores. The next save here or refresh of the jobs will put that right.",
}
NOTICE_COOKIE = "career_notice"


def _done(path: str, notice: str = "saved") -> Response:
    """Back to the page, which says so once: a cookie, so a reload doesn't repeat it."""
    response = RedirectResponse(path, status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(
        NOTICE_COOKIE, notice, max_age=60, httponly=True, samesite="lax", secure=True
    )
    return response


def _profile_page(request: Request, template: str, context: dict[str, Any]) -> Response:
    notice = NOTICES.get(request.cookies.get(NOTICE_COOKIE, ""), "")
    response = templates.TemplateResponse(request, template, {**context, "notice": notice})
    if notice:
        response.delete_cookie(NOTICE_COOKIE, httponly=True, samesite="lax", secure=True)
    return response


def signed_in(request: Request) -> bool:
    """For the message page, which is shown outside the gate too."""
    return not settings().require_passcode or deps.valid(request.cookies.get(deps.COOKIE_NAME))


# --- login ---------------------------------------------------------------


@public.get("/manifest.json", include_in_schema=False)
def manifest() -> JSONResponse:
    """The manifest that lets Android Chrome install this. Public, like /static's icons."""
    return JSONResponse(
        app_manifest.build(
            name="career",
            short_name="career",
            colour="#0e0f13",
            icons=app_manifest.png_icons("/static/icons"),
        )
    )


def _csrf_refusal(request: Request) -> str:
    """Why the login form was refused. No cookie at all means the browser won't keep one."""
    if request.cookies.get(csrf.COOKIE_NAME):
        return "That form had expired. Try again."
    return "Signing in needs cookies, over https or on localhost."


REFUSALS = {
    Refusal.CANCELLED: "Signing in with Microsoft was cancelled.",
    Refusal.EXPIRED: "That sign-in expired. Try again.",
    Refusal.NOT_ALLOWED: "That Microsoft account isn't allowed here.",
    Refusal.FAILED: "Signing in with Microsoft didn't work. Try again, or use the passcode.",
}


def _login_page(request: Request, error: str = "", code: int = status.HTTP_200_OK) -> Response:
    # Absolute: the azurecontainerapps.io address answers too, but the callback comes back to
    # this one and needs the cookie the start sets.
    microsoft_url = f"{settings().app_url}/login/microsoft" if deps.microsoft.available() else ""
    return templates.TemplateResponse(
        request, "login.html", {"error": error, "microsoft_url": microsoft_url}, status_code=code
    )


@public.get("/login", response_class=HTMLResponse, include_in_schema=False)
def login_form(request: Request) -> Any:
    return _login_page(request)


@public.post("/login", include_in_schema=False)
def login(
    request: Request, passcode: str = Form(default=""), csrf_token: str = Form(default="")
) -> Any:
    # Before the passcode, so a forged post can't even try one.
    if not csrf.valid(request, csrf_token):
        return _login_page(request, _csrf_refusal(request), status.HTTP_403_FORBIDDEN)
    if not deps.check_passcode(passcode):
        # Wrong and unconfigured passcodes get the same message.
        return _login_page(request, "That passcode isn't right.", status.HTTP_401_UNAUTHORIZED)

    response = RedirectResponse("/", status_code=status.HTTP_303_SEE_OTHER)
    response.set_cookie(
        deps.COOKIE_NAME,
        deps.issue(),
        max_age=settings().cookie_max_age_seconds,
        httponly=True,
        samesite="lax",
        secure=True,
    )
    return response


@public.get("/login/microsoft", include_in_schema=False)
def microsoft_start() -> Any:
    return deps.microsoft.start()


@public.get(CALLBACK_PATH, include_in_schema=False)
def microsoft_callback(request: Request) -> Any:
    return deps.microsoft.finish(
        request,
        to="/",
        refused=lambda why: _login_page(request, REFUSALS[why], status.HTTP_403_FORBIDDEN),
    )


# --- home ------------------------------------------------------------------


@router.get("/", response_class=HTMLResponse)
def home(request: Request) -> Any:
    profile, _ = store.load_profile()
    jobs, _ = store.load_jobs()

    top_matches = sorted(
        (
            listing
            for listing in jobs.listings
            if listing.status == "new" and not is_excluded(listing)
        ),
        key=lambda listing: listing.match_score,
        reverse=True,
    )[:10]

    return templates.TemplateResponse(
        request,
        "home.html",
        {
            "profile": profile,
            "top_matches": top_matches,
            "insights": jobs.insights,
            "guidance": jobs.guidance,
        },
    )


# --- profile -----------------------------------------------------------------


@router.get("/profile", response_class=HTMLResponse)
def profile_page(request: Request) -> Any:
    return templates.TemplateResponse(request, "profile.html")


@router.get("/profile/roles", response_class=HTMLResponse)
def roles_page(request: Request) -> Any:
    profile, _ = store.load_profile()
    marked = forms.newest_first(profile.roles)
    return _profile_page(
        request, "profile_roles.html", {"profile": profile, "marked_roles": marked}
    )


@router.get("/profile/certifications", response_class=HTMLResponse)
def certifications_page(request: Request) -> Any:
    certs = store.load_profile()[0].certifications
    marked = forms.newest_first(certs)
    return _profile_page(request, "profile_certifications.html", {"marked_certifications": marked})


@router.get("/profile/skills", response_class=HTMLResponse)
def skills_page(request: Request) -> Any:
    profile, _ = store.load_profile()
    marked = forms.newest_first(profile.roles)
    return _profile_page(
        request, "profile_skills.html", {"profile": profile, "marked_roles": marked}
    )


@router.get("/profile/preferences", response_class=HTMLResponse)
def preferences_page(request: Request) -> Any:
    profile, _ = store.load_profile()
    return _profile_page(
        request,
        "profile_preferences.html",
        {
            "preferences": profile.preferences,
            "boxes": forms.boxes(profile.preferences),
            "arrangements": forms.ARRANGEMENTS,
            "unmeasurable": forms.unmeasurable(profile.preferences),
            "towns": sorted(UK_PLACES),
        },
    )


def _save_and_rescore(
    path: str, change: Callable[[Profile], Profile], notice: str = "saved"
) -> Response:
    """Save the profile, then rescore the jobs; the second write can fail alone."""
    store.update_profile(change)
    try:
        rescore()
    except Exception:
        logger.exception("the profile was saved, but the jobs were not scored again")
        notice = "not-rescored"
    return _done(path, notice)


@router.post("/profile/skills")
def update_skills(posted: Posted) -> Any:
    """Every skill list at once, so adding to one can't drop what was typed in another."""

    def change(p: Profile) -> Profile:
        marks = forms.marks(p.roles)
        gone = [
            value
            for name, value in posted.items()
            if name.startswith("add_")
            and value.strip()
            and name.removeprefix("add_") not in (*marks, "extra")
        ]
        kind, _, removed = posted.get("remove", "").partition(" ")
        if gone or (removed and kind not in (*marks, "extra")):
            what = f"{', '.join(gone)} wasn't added" if gone else f"{removed} wasn't removed"
            raise InvalidInput(
                f"A role was changed or deleted after this page was opened, so {what}. "
                "Nothing was saved. Check the roles below and try again.",
                status.HTTP_409_CONFLICT,
            )
        roles = tuple(
            replace(role, skills=forms.tags(posted, mark, role.skills))
            for mark, role in zip(marks, p.roles, strict=True)
        )
        extra = forms.tags(posted, "extra", p.extra_skills)
        return replace(p, roles=roles, extra_skills=extra)

    return _save_and_rescore("/profile/skills", change)


@router.post("/profile/preferences")
def update_preferences(posted: Posted) -> Any:
    return _save_and_rescore(
        "/profile/preferences",
        lambda p: p.with_preferences(forms.preferences(posted, p.preferences)),
    )


def _edit_lost(what: str, form: str | None) -> InvalidInput:
    """An edit to an entry that has changed since; given back on the add form, not its own."""
    return InvalidInput(
        f"That {what} was changed or deleted after this page was opened, so your edit wasn't "
        f"saved. What you typed is here: copy it across, or add it as a new {what}.",
        status.HTTP_409_CONFLICT,
        form=form,
    )


def _delete_lost(what: str) -> InvalidInput:
    return InvalidInput(
        f"That {what} was already deleted, or changed after this page was opened. "
        "Nothing was deleted just now.",
        status.HTTP_409_CONFLICT,
        form="",
    )


@router.post("/profile/roles")
def add_role(posted: Posted) -> Any:
    role = forms.role(posted)
    store.update_profile(lambda p: p.with_role(role))
    return _done("/profile/roles")


@router.post("/profile/roles/{mark}")
def update_role(mark: str, posted: Posted) -> Any:
    def change(p: Profile) -> Profile:
        index = forms.position(p.roles, mark)
        if index is None:
            with suppress(InvalidInput):
                if forms.role(posted) in [replace(r, skills=()) for r in p.roles]:
                    return p
            raise _edit_lost("role", "/profile/roles")
        # Skills are edited on the skills page, so keep the role's existing ones.
        return p.with_role_at(index, replace(forms.role(posted), skills=p.roles[index].skills))

    store.update_profile(change)
    return _done("/profile/roles")


@router.post("/profile/roles/{mark}/delete")
def delete_role(mark: str) -> Any:
    def change(p: Profile) -> Profile:
        index = forms.position(p.roles, mark)
        if index is None:
            raise _delete_lost("role")
        return p.without_role_at(index)

    return _save_and_rescore("/profile/roles", change, "deleted")


@router.post("/profile/certifications")
def add_certification(posted: Posted) -> Any:
    cert = forms.certification(posted)
    store.update_profile(lambda p: p.with_certification(cert))
    return _done("/profile/certifications")


@router.post("/profile/certifications/{mark}")
def update_certification(mark: str, posted: Posted) -> Any:
    def change(p: Profile) -> Profile:
        index = forms.position(p.certifications, mark)
        if index is None:
            with suppress(InvalidInput):  # as for a role
                if forms.certification(posted, p.certifications) in p.certifications:
                    return p
            raise _edit_lost("certification", "/profile/certifications")
        cert = forms.certification(posted, p.certifications[index : index + 1])
        return p.with_certification_at(index, cert)

    store.update_profile(change)
    return _done("/profile/certifications")


@router.post("/profile/certifications/{mark}/delete")
def delete_certification(mark: str) -> Any:
    def change(p: Profile) -> Profile:
        index = forms.position(p.certifications, mark)
        if index is None:
            raise _delete_lost("certification")
        return p.without_certification_at(index)

    store.update_profile(change)
    return _done("/profile/certifications", "deleted")


# --- jobs ------------------------------------------------------------------


@router.get("/jobs", response_class=HTMLResponse)
def jobs_page(
    request: Request,
    status_filter: str = "new",
    show_excluded: bool = False,
    moved_source: str = "",
    moved_id: str = "",
    moved_from: str = "",
) -> Any:
    profile, _ = store.load_profile()
    jobs, _ = store.load_jobs()
    # Read from the document, so a reload never claims a move that didn't happen.
    moved = jobs.listing((moved_source, moved_id))
    if moved is not None and (moved.status == moved_from or moved_from not in LISTING_STATUSES):
        moved = None
    listings = [listing for listing in jobs.listings if listing.status == status_filter]
    # Excluded listings stay cached (preferences change) but are hidden from "new".
    excluded = 0
    if status_filter == "new":
        excluded = sum(1 for listing in listings if is_excluded(listing))
        if not show_excluded:
            listings = [listing for listing in listings if not is_excluded(listing)]
    listings.sort(key=lambda listing: listing.match_score, reverse=True)
    return templates.TemplateResponse(
        request,
        "jobs.html",
        {
            "listings": listings,
            "status_filter": status_filter,
            "excluded": excluded,
            "show_excluded": show_excluded,
            "tab": _jobs_tab(
                {"status_filter": status_filter, "show_excluded": str(show_excluded).lower()}
            ),
            "profile": profile,
            "insights": jobs.insights,
            "moved": moved,
            "moved_from": moved_from,
        },
    )


@router.post("/jobs/status")
def update_job_status(posted: Posted) -> Any:
    """Move a job and go back to its tab. Named in the form: ids may hold a slash."""
    key = (posted.get("source", ""), posted.get("external_id", ""))
    new_status = posted.get("new_status", "")
    tab = _jobs_tab(posted)
    if new_status not in LISTING_STATUSES:
        raise InvalidInput("Pick where to move the job.")
    previous = ""

    def change(jobs: JobsDocument) -> JobsDocument:
        nonlocal previous
        listing = jobs.listing(key)
        if listing is None:
            raise InvalidInput("That job is no longer in the list.", status.HTTP_409_CONFLICT)
        previous = listing.status
        # An Undo says what it undoes. Pressed twice, it has already been done.
        undoing = posted.get("undoing")
        if undoing is not None and previous not in (undoing, new_status):
            raise InvalidInput(
                f"That job was moved to {previous.capitalize()} since, so nothing was undone.",
                status.HTTP_409_CONFLICT,
            )
        return jobs.with_listing_status(key, new_status)

    store.update_jobs(change)
    if previous == new_status:  # pressed twice: it came from this tab
        previous = tab["status_filter"]
    moved = {"moved_source": key[0], "moved_id": key[1], "moved_from": previous}
    return RedirectResponse(
        f"/jobs?{urlencode({**tab, **moved})}", status_code=status.HTTP_303_SEE_OTHER
    )


def _jobs_tab(posted: Mapping[str, str]) -> dict[str, str]:
    """The tab and filter a jobs form was posted from, as a query."""
    tab = {"status_filter": posted.get("status_filter", "")}
    if tab["status_filter"] not in LISTING_STATUSES:
        tab["status_filter"] = "new"
    if posted.get("show_excluded") == "true":
        tab["show_excluded"] = "true"
    return tab


@router.post("/jobs/refresh")
def refresh_jobs() -> Any:
    """Run the scheduled pipeline now, minus the slow advancement-guidance step."""
    run_pipeline(with_guidance=False)
    return RedirectResponse("/jobs", status_code=status.HTTP_303_SEE_OTHER)


# --- insights ----------------------------------------------------------------


@router.get("/insights", response_class=HTMLResponse)
def insights_page(request: Request) -> Any:
    jobs, _ = store.load_jobs()
    return templates.TemplateResponse(
        request,
        "insights.html",
        {"insights": jobs.insights, "guidance": jobs.guidance},
    )


@router.post("/insights/refresh")
def refresh_insights() -> Any:
    """The same pipeline `/jobs/refresh` runs — only the redirect differs."""
    run_pipeline()
    return RedirectResponse("/insights", status_code=status.HTTP_303_SEE_OTHER)


# --- refusals ------------------------------------------------------------------


# The pages, by the start of their address, for a way back from what's under them.
SECTIONS = {
    "/profile/roles": "Roles",
    "/profile/certifications": "Certifications",
    "/profile/skills": "Skills",
    "/profile/preferences": "Job preferences",
    "/profile": "Profile",
    "/jobs": "Jobs",
    "/insights": "Insights",
}


def section(path: str) -> str | None:
    """The page `path` is under."""
    return next((s for s in SECTIONS if path == s or path.startswith(f"{s}/")), None)


def message_page(request: Request, message: str, status_code: int) -> Response:
    """A message with a way back, for anything with no form to show it on."""
    back = section(request.url.path)
    return templates.TemplateResponse(
        request,
        "message.html",
        {
            "message": message,
            "signed_in": signed_in(request),
            "back": back or "/",
            "label": SECTIONS.get(back or "", "Home"),
        },
        status_code=status_code,
    )


_FORM_PAGES: dict[str | None, Callable[[Request], Response]] = {
    "/profile/roles": roles_page,
    "/profile/certifications": certifications_page,
    "/profile/skills": skills_page,
    "/profile/preferences": preferences_page,
    "/insights": insights_page,
}


def refused_page(
    request: Request,
    posted: Mapping[str, str],
    message: str,
    status_code: int,
    *,
    part: str = "",
    form: str | None = None,
) -> Response:
    """The page a refused form was on, with `message` beside it and what was typed kept."""
    back = section(request.url.path)
    if form is None:
        # Only the profile's forms have anything typed in them to sit beside.
        form = request.url.path if request.url.path.startswith("/profile/") else ""
    request.state.refusal = forms.Refusal(form, forms.FormState(message, part, posted))
    response: Response
    if back == "/jobs":
        tab = _jobs_tab(posted)
        response = jobs_page(request, tab["status_filter"], "show_excluded" in tab)
    elif (page := _FORM_PAGES.get(back)) is not None:
        response = page(request)
        if not getattr(request.state, "refusal_shown", False):
            # Another write changed or deleted the entry, and its form with it.
            what = "role" if back == "/profile/roles" else "certification"
            lost = _delete_lost(what) if form.endswith("/delete") else _edit_lost(what, back)
            state = forms.FormState(str(lost), "", posted)
            request.state.refusal = forms.Refusal(lost.form or "", state)
            response = page(request)
    else:
        return message_page(request, message, status_code)
    response.status_code = status_code
    return response
