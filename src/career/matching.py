"""Rule-based relevance scoring: token overlap, not an LLM call per listing."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

from .contract import contract_type
from .distance import distance_miles, find_known_place, find_place_outside_uk
from .model import JobListing, Profile

_WORD_RE = re.compile(r"[a-z0-9+#.]+")

# Phrases that say how a role is worked, checked in work_arrangement's order.
_FULLY_REMOTE_RE = re.compile(r"\b(?:fully|100%|entirely|completely)[\s-]+remote\b")
_HYBRID_RE = re.compile(r"\bhybrid\b")
_NOT_REMOTE_RE = re.compile(r"\b(?:not|no|non)[\s-]+(?:a[\s-]+)?remote\b")
_REMOTE_RE = re.compile(r"\bremote\b|\bwork(?:ing)? from home\b|\bwfh\b|\bhome[\s-]based\b")
_ON_SITE_RE = re.compile(r"\bon[\s-]?site\b|\boffice[\s-]based\b|\bin[\s-]office\b")


def tokenize(text: str) -> set[str]:
    """Lowercased word tokens ("Node.js" -> "node.js"), less a sentence's closing "."."""
    return {token.rstrip(".") for token in _WORD_RE.findall(text.lower())}


# Filler words a skill's name carries that say nothing about the skill, so
# "Infrastructure as Code" needn't find "as" in a listing to match.
_SKILL_FILLER_WORDS = frozenset({"a", "an", "and", "as", "for", "in", "of", "on", "the", "to", "&"})

# "Azure Kubernetes Service (AKS)": a name, then an abbreviation in brackets.
_SKILL_WITH_ABBREVIATION_RE = re.compile(r"^(?P<name>.*?)\s*\((?P<short>[^()]*)\)\s*$")


def _skill_words(text: str) -> list[str]:
    """`tokenize`'s words, in order, less filler words and a trailing plural "s",
    dropped the same way on both sides."""
    words = (word.rstrip(".") for word in _WORD_RE.findall(text.lower()))
    return [
        w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
        for w in words
        if w and w not in _SKILL_FILLER_WORDS
    ]


def skill_matcher(listing_text: str) -> Callable[[str], bool]:
    """A predicate for whether a skill is mentioned in `listing_text`.

    As a phrase, not a bag of words: "Team Leadership" mustn't match "team"
    and "leadership" in different sentences. A bracketed abbreviation matches
    on either form.
    """
    words = _skill_words(listing_text)
    # Every run of up to `longest` words, so each skill is one membership test.
    longest = 8
    phrases = {
        tuple(words[i : i + n]) for n in range(1, longest + 1) for i in range(len(words) - n + 1)
    }

    def mentions(skill: str) -> bool:
        match = _SKILL_WITH_ABBREVIATION_RE.match(skill)
        forms = [match["name"], match["short"]] if match else [skill]
        return any((phrase := tuple(_skill_words(form))) and phrase in phrases for form in forms)

    return mentions


# Seniority words, left out of title matching so "Senior DevOps Engineer"
# matches a wanted "DevOps Engineer".
_SENIORITY_WORDS = frozenset(
    {
        "senior", "sr", "junior", "jr", "lead", "principal", "staff", "head",
        "chief", "mid", "level", "graduate", "trainee", "intern", "i", "ii",
        "iii", "iv", "of", "and", "the", "&", "-",
    }
)  # fmt: skip


def _title_words(title: str) -> set[str]:
    return tokenize(title) - _SENIORITY_WORDS


def _matching_title(listing_title: str, titles: tuple[str, ...]) -> str | None:
    """The first of `titles` whose every word appears in `listing_title`, in any order."""
    listing_words = tokenize(listing_title)
    for title in titles:
        words = _title_words(title)
        if words and words <= listing_words:
            return title
    return None


def work_arrangement(listing: JobListing) -> str | None:
    """The listing's work arrangement ("remote", "hybrid" or "onsite"), or None.

    Mostly from the description: "fully remote" wins, then hybrid, then "not
    remote", then remote, then on-site.
    """
    text = f"{listing.location} {listing.title} {listing.description}".lower()
    if _FULLY_REMOTE_RE.search(text):
        return "remote"
    if _HYBRID_RE.search(text):
        return "hybrid"
    if _NOT_REMOTE_RE.search(text):
        return "onsite"
    if _REMOTE_RE.search(text):
        return "remote"
    if _ON_SITE_RE.search(text):
        return "onsite"
    return None


# What each part of a score is worth at most; the total is capped at 100.
TITLE_POINTS = 60.0
SKILL_POINTS = 40.0
LOCATION_POINTS = 10.0


@dataclass(frozen=True)
class Check:
    """One job preference applied to one listing: "pass", "fail" or "unknown" (not excluded)."""

    name: str
    status: str
    detail: str
    reason: str = ""


@dataclass(frozen=True)
class Breakdown:
    """Everything `score` weighed for one listing, which the Jobs page shows as is."""

    checks: tuple[Check, ...]
    matched_title: str | None
    title_points: float
    matched_skills: tuple[str, ...]
    missing_skills: tuple[str, ...]
    skill_points: float
    matched_location: str | None
    location_points: float

    @property
    def failed(self) -> Check | None:
        return next((check for check in self.checks if check.status == "fail"), None)

    @property
    def total(self) -> float:
        if self.failed is not None:
            return 0.0
        return round(min(100.0, self.title_points + self.skill_points + self.location_points), 1)


def score(listing: JobListing, profile: Profile) -> tuple[float, tuple[str, ...]]:
    """A 0-100 relevance score for `listing` against `profile`, with reasons.

    A failed preference zeroes it. Salary and distance only exclude when known
    for the listing: "can't tell" isn't "too far". "remote" needs a listing that
    says so; "hybrid" only excludes one that says on-site. Past the exclusions:
    the title match (60), the share of skills mentioned (up to 40), and a
    desired location (10).
    """
    result = breakdown(listing, profile)
    if result.failed is not None:
        return 0.0, (result.failed.reason,)

    reasons: list[str] = []
    if result.matched_title is not None:
        reasons.append(f"title matches a role you want: '{result.matched_title}'")
    if result.matched_skills:
        reasons.append(f"matches skills: {', '.join(sorted(result.matched_skills)[:5])}")
    if result.matched_location is not None:
        reasons.append(f"location matches a place you want: '{result.matched_location}'")
    return result.total, tuple(reasons)


def breakdown(listing: JobListing, profile: Profile) -> Breakdown:
    """Every check and signal `score` uses, without stopping at the first exclusion."""
    prefs = profile.preferences.usable()
    checks: list[Check] = []

    matched_title = _matching_title(listing.title, prefs.desired_titles)
    if prefs.desired_titles:
        if matched_title is not None:
            checks.append(Check("Title keywords", "pass", f"matches '{matched_title}'"))
        else:
            checks.append(
                Check(
                    "Title keywords",
                    "fail",
                    f"title contains none of {', '.join(prefs.desired_titles)}",
                    "excluded: title doesn't match a role you want",
                )
            )

    if prefs.excluded_companies:
        if listing.company.lower() in {c.lower() for c in prefs.excluded_companies}:
            checks.append(
                Check(
                    "Excluded companies",
                    "fail",
                    f"{listing.company} is on your list",
                    f"excluded: you asked to skip {listing.company}",
                )
            )
        else:
            checks.append(Check("Excluded companies", "pass", "not one you've excluded"))

    listing_text = tokenize(f"{listing.title} {listing.description}")

    if prefs.required_keywords:
        mentioned = [k for k in prefs.required_keywords if tokenize(k) <= listing_text]
        if mentioned:
            checks.append(Check("Description keywords", "pass", f"mentions {', '.join(mentioned)}"))
        else:
            checks.append(
                Check(
                    "Description keywords",
                    "fail",
                    f"mentions none of {', '.join(prefs.required_keywords)}",
                    f"excluded: doesn't mention any of {', '.join(prefs.required_keywords)}",
                )
            )

    arrangement = work_arrangement(listing)
    said = {"remote": "remote", "hybrid": "hybrid", "onsite": "on-site"}.get(arrangement or "")
    if prefs.work_arrangement == "remote":
        if arrangement == "remote":
            checks.append(Check("Work arrangement", "pass", "says it's fully remote"))
        else:
            checks.append(
                Check(
                    "Work arrangement",
                    "fail",
                    f"says it's {said}" if said else "doesn't say it's remote",
                    "excluded: you're only looking for fully remote roles",
                )
            )
    elif prefs.work_arrangement == "hybrid":
        if arrangement == "onsite":
            checks.append(
                Check(
                    "Work arrangement",
                    "fail",
                    "says it's on-site",
                    "excluded: on-site, and you're looking for remote or hybrid roles",
                )
            )
        elif arrangement is None:
            checks.append(Check("Work arrangement", "unknown", "doesn't say, so not excluded"))
        else:
            checks.append(Check("Work arrangement", "pass", f"says it's {said}"))

    if prefs.contract_type != "any":
        checks.append(_contract_check(contract_type(listing), prefs.contract_type))

    if prefs.min_salary is not None:
        known_salary = listing.salary_max or listing.salary_min
        if known_salary is None:
            checks.append(Check("Minimum salary", "unknown", "not stated, so not excluded"))
        elif known_salary < prefs.min_salary:
            checks.append(
                Check(
                    "Minimum salary",
                    "fail",
                    f"tops out at £{known_salary:,.0f}, below £{prefs.min_salary:,.0f}",
                    f"excluded: salary tops out below your minimum of {prefs.min_salary:,.0f}",
                )
            )
        else:
            checks.append(Check("Minimum salary", "pass", f"up to £{known_salary:,.0f}"))

    if prefs.max_distance_miles is not None:
        checks.append(
            _distance_check(listing, prefs.home_location, prefs.max_distance_miles, arrangement)
        )

    skills = profile.all_skills
    mentions = skill_matcher(f"{listing.title} {listing.description}")
    matched_skills = tuple(s for s in skills if mentions(s))
    missing_skills = tuple(s for s in skills if s not in matched_skills)

    matched_location = None
    if prefs.desired_locations:
        listing_location_tokens = tokenize(listing.location)
        matched_location = next(
            (loc for loc in prefs.desired_locations if tokenize(loc) & listing_location_tokens),
            None,
        )

    return Breakdown(
        checks=tuple(checks),
        matched_title=matched_title,
        title_points=TITLE_POINTS if matched_title is not None else 0.0,
        matched_skills=matched_skills,
        missing_skills=missing_skills,
        skill_points=SKILL_POINTS * len(matched_skills) / len(skills) if skills else 0.0,
        matched_location=matched_location,
        location_points=LOCATION_POINTS if matched_location is not None else 0.0,
    )


def _contract_check(said: str | None, wanted: str) -> Check:
    if said is None:
        return Check("Contract type", "unknown", "doesn't say, so not excluded")
    detail = f"says it's {'permanent or contract' if said == 'both' else f'a {said} role'}"
    if said in ("both", wanted):
        return Check("Contract type", "pass", detail)
    return Check(
        "Contract type",
        "fail",
        detail,
        f"excluded: {said}, and you're looking for {wanted} roles",
    )


def _distance_check(
    listing: JobListing, home: str, max_miles: float, arrangement: str | None
) -> Check:
    if arrangement == "remote":
        return Check("Distance", "pass", "remote, so distance doesn't apply")
    miles = distance_miles(home, listing.location)
    if miles is not None:
        if miles > max_miles:
            return Check(
                "Distance",
                "fail",
                f"about {miles:.0f} miles from {home}, over {max_miles:.0f}",
                f"excluded: about {miles:.0f} miles from {home}, "
                f"further than the {max_miles:.0f} you want",
            )
        return Check("Distance", "pass", f"about {miles:.0f} miles from {home}")
    # Only against a UK home the gazetteer can place.
    if find_place_outside_uk(listing.location) is not None and find_known_place(home):
        return Check(
            "Distance",
            "fail",
            f"{listing.location} is outside the UK",
            f"excluded: {listing.location} is outside the UK, further than the "
            f"{max_miles:.0f} miles you want",
        )
    return Check("Distance", "unknown", "location not recognised, so not excluded")


def is_excluded(listing: JobListing) -> bool:
    """Whether `score` excluded this listing outright: a zero score and an "excluded:" reason."""
    return listing.match_score == 0.0 and any(
        reason.startswith("excluded:") for reason in listing.match_reasons
    )


def score_all(listings: tuple[JobListing, ...], profile: Profile) -> tuple[JobListing, ...]:
    """Return `listings` with `match_score`/`match_reasons` filled in, unsorted."""
    from dataclasses import replace

    scored = []
    for listing in listings:
        match_score, reasons = score(listing, profile)
        scored.append(replace(listing, match_score=match_score, match_reasons=reasons))
    return tuple(scored)
