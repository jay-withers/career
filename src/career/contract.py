"""Whether a listing says it is permanent or contract work, read from its board and its words.

The plainest kind of statement that answers wins, so a hint never argues with a label. Anything
unclear is None: a wrong answer hides a job, and no answer only leaves it on show.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from itertools import pairwise

from .model import JobListing

_PERM = r"perm(?:anent)?"
_CONTRACT = r"(?:fixed[ -]term(?: contract)?|ftc|contract(?:or)?|freelance|temp(?:orary)?)"
_EITHER = (
    rf"(?:{_PERM}(?: or (?:an? )?| ?/ ?){_CONTRACT}"
    rf"|{_CONTRACT}(?: or (?:an? )?| ?/ ?|[ -]to[ -]){_PERM})"
)
_ANSWER = rf"(?:{_EITHER}|{_PERM}|{_CONTRACT})"
# What follows when the word belongs to something else: "contract management", "permanent team".
_OTHER = (
    r"(?:types?|hours|lengths?|duration|value|manag|negotiat|test|admin|law|legal|review|renewal"
    r"|notice|complian|commercial|procure|performance|support|specialist|officer|award|deliver"
    r"|way|secretary|works|recruit|placement|residen|right|health|disab|staff|employees|team|workers"
    r"|deposit|rates?\b|mortgage|bond|saving|loan|regulat|accommodation)"
)
_NOT_OTHER = rf"\b(?! {_OTHER})"
_JOB = (
    r"(?:role|position|job|vacancy|post|assignment|opportunity|appointment|hire)\b"
    r"(?! (?:of|credentials)\b)"
)
_ENGINEER = r"(?:engineer|developer|architect|programmer|sre)\b"
_MONTHS = (
    r"(?:\d+|one|two|three|four|six|nine|twelve|eighteen)\+?"
    r"(?: ?(?:-|to) ?\d+)?[ -]*(?:month|week)s?\b"
)
_IR35 = r"(?:(?:inside|outside) (?:of )?ir35\b|ir35(?: status)?\W{1,3}(?:inside|outside)\b)"
_DAY_PAY = r"£\d{3,}(?:\.\d+)?(?: ?(?:-|to) ?£?\d{3,}(?:\.\d+)?)? ?(?:per|a|/|p) ?(?:day|d)\b"
_FACT = rf"(?:remote|hybrid|on-?site|{_IR35}|{_MONTHS}|immediate|asap)"
# Describing words between "permanent" and "role", none of them starting another phrase.
_WORDS = (
    rf"(?:(?!(?:for|to|of|the|and|or|in|with|an?|on|at|our|your|by|from|that|who)\b|{_OTHER})"
    r"[\w/+#&-]+,? ){0,4}"
)

# --- the advert's labels ---------------------------------------------------------

_LABEL = (
    r"\b(?:(?:contract |employment |job |position |role |engagement |work )?types?"
    r"|employment(?: status| basis)?|status|tenure|basis|position|role)"
)
_COLON = r"(?: ?: ?| ?- | -)"
_LABEL_RE = re.compile(
    rf"{_LABEL}{_COLON}(?:(?:full|part)[ -]time\W{{1,3}}(?:and )?)?(?:{_MONTHS} )?"
    rf"(?P<answer>{_ANSWER}(?:(?:, ?| and ){_ANSWER})*){_NOT_OTHER}"
)
_CONTRACT_LABEL_RE = re.compile(
    rf"(?<!smart )\bcontract(?: (?:length|duration|term))?{_COLON}(?:initial )?"
    rf"(?:(?P<permanent>{_PERM}\b)|{_MONTHS}(?! (?:notice|probation)))"
)
_LABEL_ALONE_RE = re.compile(rf"(?:{_LABEL}|contract)\W*")
_ANSWER_LINE_RE = re.compile(rf"(?:(?:full|part)[ -]time\W{{1,3}})?{_ANSWER}\b")

# --- statements about this role --------------------------------------------------

# Before a match, it's somebody else's role or a deal the employer has.
_ELSEWHERE_RE = re.compile(
    r"\b(?:experience|background|worked|previous|prior|manag(?:e|ing)|deliver(?:s|ing)?|win|won"
    r"|awarded|negotiate|right to work|sign(?:ed)?|suppliers?|vendors?|customers|secured"
    r"|remotely|relocat\w+)\b[^,]{0,40}$"
)
# Most of an advert has none of these, and isn't worth the patterns below.
_RELEVANT_RE = re.compile(r"perm|contract|ftc|fixed|freelance|temp|ir35|rate|£")
_AGENCY_RE = re.compile(r"\b(?:employment|recruitment) (?:agency|business)\b")
_OFFER_RE = re.compile(
    rf"\b{_EITHER}\b(?=$|[,)/(:]| -| (?:{_JOB}|basis|considered|available|welcome|options?\b))"
)
_ROLE_IS = (
    r"\b(?:this|it|role|position|job|vacancy|post|opportunity)(?: is|'s| will be)"
    rf"(?: offered)?(?: (?:an?|on an?))? (?:{_MONTHS} )?{_WORDS}"
)
_PERMANENT_RE = re.compile(
    "|".join(
        (
            rf"\b{_PERM},? {_WORDS}(?:{_JOB}|{_ENGINEER})",
            rf"\b{_PERM} employment contract\b",
            rf"{_ROLE_IS}{_PERM}{_NOT_OTHER}",
            rf"\bon an? {_WORDS}{_PERM},? {_WORDS}basis\b",
            rf"\bas an? {_PERM} (?:employee|member)\b",
            rf"\b(?:full|part)[ -]time\W{{1,3}}(?:and )?{_PERM}{_NOT_OTHER}",
            rf"\b{_PERM}\W{{1,3}}(?:and )?(?:full|part)[ -]time\b",
            rf"(?:^|, |\(|/ ?|- ){_PERM}(?=$|[,)/]| -)",
        )
    )
)
_CONTRACT_RE = re.compile(
    "|".join(
        (
            rf"(?<!smart )\b{_CONTRACT} {_WORDS}(?:{_JOB}|{_ENGINEER})",
            rf"{_ROLE_IS}{_CONTRACT}{_NOT_OTHER}",
            rf"\bon an? {_WORDS}{_CONTRACT} basis\b",
            rf"\binitial contract (?:of|for) {_MONTHS}",
            rf"(?:^|[,(] ?|- |\bor )(?:an? |initial )*{_MONTHS} "
            rf"(?:{_WORDS})(?:contract|ftc){_NOT_OTHER}",
            rf"\b{_MONTHS} (?:fixed[ -]term|ftc){_NOT_OTHER}",
            r"\bfixed[ -]term contract\b",
            rf"(?:^|, |\()(?:contract|freelance|temporary)(?:,| -) (?:£|{_FACT})",
            rf"(?:£[^,]*|{_FACT}), contract$",
            r"^(?:fixed[ -]term|ftc|freelance|temporary)$",
        )
    )
)

# --- hints, which only count when nothing above answered ---------------------------

_HINT_RE = re.compile(
    "|".join(
        (
            rf"\b(?:for|on|offering|offered|need|seeking) an? (?:initial )?{_MONTHS} {_WORDS}"
            rf"contract\b(?! (?:with|for|to)\b){_NOT_OTHER}",
            r"(?:^|\b(?:competitive|excellent|good|great|market) )(?:day|daily)[ -]rate\b"
            r"(?=$|[,:(]| of| up| -| £| negotiable)",
            r"\b(?:day|daily)[ -]rate(?: of| up to|:)? £",
            _IR35,
            _DAY_PAY,
        )
    )
)
_NOT_PAY_RE = re.compile(
    r"\b(?:on-call|call-?out|allowance|expenses|budget|advis\w+|contractors?|whether|calculat\w+"
    r"|determin\w+|assess\w*|experience|sav(?:e|es|ing))\b"
)
_ANNUAL_RE = re.compile(r"\bper annum\b|\bp\.a\b|£\d{2,3}k\b|£\d{2,3},\d{3}\b")
_BY_THE_DAY_RE = re.compile(r"\b(?:a|per) day\b")

# --- titles ------------------------------------------------------------------------

_TECH = (
    r"(?:devops|devsecops|sre|cloud|platform|azure|aws|gcp|kubernetes|infrastructure|software"
    r"|linux|python|java|\.net|terraform|it)"
)
_SENIORITY = r"(?:(?:senior|lead|principal|junior|staff) )*"


def _title_re(words: str) -> re.Pattern[str]:
    """`words` set apart in a title, or beside the job's name. Elsewhere they can be the
    trade itself ("Contract Manager", "Permanent Way Engineer")."""
    return re.compile(
        rf"^{words}(?:$|\||:| -)|(?:[(\[|,/:]| -) ?{words}(?=$| ?[()\]|,/:]| -)"
        rf"|(?:^|\b{_TECH} ){words} {_SENIORITY}{_TECH}\b"
        rf"|^{words} (?!{_OTHER})(?:[^ (|,]+ ){{1,4}}{_ENGINEER}"
        rf"|\b(?:{_ENGINEER}|{_TECH}) {words}$"
    )


_TITLE_PERMANENT_RE = _title_re(_PERM)
_TITLE_CONTRACT_RE = _title_re(_CONTRACT)
_TITLE_COVER_RE = re.compile(r"\b(?:maternity|paternity) cover\b")

# --- tidying -----------------------------------------------------------------------

# What a listing says it isn't, up to the next comma or sentence.
_NOT_RE = re.compile(
    r"\b(?:not|cannot|can't|isn't|aren't|won't|unable to|without|rather than|instead of"
    r"|no(?= [a-z])|non(?=[ -]))\b.*?(?=[,;(|]|[.!?](?: |$)| - | but |$)"
)
# A contract that may become permanent is still a contract.
_MAYBE_LATER_RE = re.compile(
    r"\b(?:possibility|potential|chance|option|scope|view to|lead(?:ing)? to|become)"
    rf"(?: (?!or\b)\w+){{0,3}} {_PERM}\b(?! or )"
)


def contract_type(listing: JobListing) -> str | None:
    """Which of "permanent", "contract" (any fixed term) or "both" it says, or None."""
    title = _tidy(listing.title)
    lines = [line for raw in listing.description.splitlines() if (line := _tidy(raw))]
    clauses = _clauses(lines)
    extensions = listing.raw_payload.get("detected_extensions") or {}
    board = " ".join(
        str(said or "").lower()
        for said in (extensions.get("schedule_type"), listing.raw_payload.get("type_search"))
    )
    if said := _labelled(lines):
        return said
    # Ahead of the board, whose one value can't say that either would do.
    if _stated(_OFFER_RE, (title, *clauses)):
        return "both"
    return (
        _said(re.search(rf"\b{_PERM}\b", board), re.search(rf"\b{_CONTRACT}\b", board))
        or _said(
            _TITLE_PERMANENT_RE.search(title) or _PERMANENT_RE.search(title),
            _TITLE_CONTRACT_RE.search(title)
            or _TITLE_COVER_RE.search(title)
            or _CONTRACT_RE.search(title)
            or _HINT_RE.search(title),
        )
        or _said(
            _stated(_PERMANENT_RE, clauses),
            _stated(_CONTRACT_RE, clauses) or _contract_alone(lines),
        )
        or _said(
            None,
            _hinted(clauses) or _BY_THE_DAY_RE.search(str(extensions.get("salary") or "")),
        )
    )


def _tidy(line: str) -> str:
    """Lowercased and plainly punctuated, less what it says it isn't or may become."""
    line = re.sub(r"[\u2010-\u2015]", "-", line.lower().replace("\u2019", "'"))
    line = re.sub(r"\b(?:e\.g|i\.e)\.", "", line.replace("*", " ").replace("\u2022", "|"))
    line = _NOT_RE.sub("", " ".join(line.split()))
    line = _MAYBE_LATER_RE.sub("", line)
    # A permanent job's contract isn't contract work.
    return re.sub(rf"\b{_PERM} contract\b", "permanent role", line).strip()


def _clauses(lines: Iterable[str]) -> list[str]:
    """Each sentence, or item of a "a | b" list, without an agency's legal footer."""
    parts = (p.strip(" .!?-") for line in lines for p in re.split(r"[|;]|[.!?](?: |$)", line))
    return [p for p in parts if _RELEVANT_RE.search(p) and not _AGENCY_RE.search(p)]


def _labelled(lines: list[str]) -> str | None:
    """What the advert's labels answer, on their line or the next."""
    answers = []
    for line, after in pairwise([*lines, ""]):
        if _LABEL_ALONE_RE.fullmatch(line) and _ANSWER_LINE_RE.match(after):
            line = f"type: {after}"
        answers += [match["answer"] for match in _LABEL_RE.finditer(line)]
        answers += [match["permanent"] or "contract" for match in _CONTRACT_LABEL_RE.finditer(line)]
    said = " ".join(answers)
    return _said(re.search(rf"\b{_PERM}\b", said), re.search(rf"\b{_CONTRACT}\b", said))


def _stated(pattern: re.Pattern[str], clauses: Iterable[str]) -> bool:
    return any(
        not _ELSEWHERE_RE.search(clause[: match.start()])
        for clause in clauses
        for match in pattern.finditer(clause)
    )


def _contract_alone(lines: list[str]) -> bool:
    """The bare word among other facts about the job; on its own it's only a heading."""
    if any("|" in line and "contract" in re.split(r" ?\| ?", line) for line in lines):
        return True
    return any(
        "contract" in pair and any(re.fullmatch(_FACT, line) for line in pair)
        for pair in pairwise(lines)
    )


def _hinted(clauses: list[str]) -> bool:
    if any(_ANNUAL_RE.search(clause) for clause in clauses):
        return False
    return _stated(_HINT_RE, (clause for clause in clauses if not _NOT_PAY_RE.search(clause)))


def _said(permanent: object, contract: object) -> str | None:
    if permanent and contract:
        return "both"
    return "permanent" if permanent else "contract" if contract else None
