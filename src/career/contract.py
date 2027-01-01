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
# What may follow, so "contract" isn't "contract automation" or "contract-free".
_END = r"(?=$|[,.;:()|/]| [(-])"
_THEN = (
    r"(?=$|[,.;:()|/]| [(-]| (?:for|until|to|from|in|at|on|with|via|and|or|as|is|who|where|which"
    r"|that"
    r"|based|available|offered|starting|initially|paying|covering|includes?|will|working|inside"
    r"|outside|within|required|needed|considered|only|after|due|one)\b)"
)
_JOB = (
    r"(?:role|position|job|vacancy|post|assignment|opportunity|appointment|hire"
    r"|employment contract)"
)
_ENGINEER = r"(?:engineer|developer|architect|programmer|sre)"
_MONTHS = (
    r"(?:\d+|one|two|three|four|six|nine|twelve|eighteen)\+?"
    r"(?: ?(?:-|to) ?\d+)?[ -]*(?:month|week)s?\b"
    r"(?!'? (?:notice|probation))"
)
_IR35 = r"(?:(?:inside|outside) (?:of )?ir35\b|ir35(?: status)?\W{1,3}(?:inside|outside)\b)"
_DAY_PAY = r"£\d{3,}(?:\.\d+)?(?: ?(?:-|to) ?£?\d{3,}(?:\.\d+)?)? ?(?:per|a|/|p) ?(?:day|d)\b"
_FACT = rf"(?:remote|hybrid|on-?site|{_IR35}|{_MONTHS}|immediate|asap)"

# The only words let in between "contract" and the job's name.
_TECH = (
    r"(?:devops|devsecops|sre|cloud|azure|aws|gcp|kubernetes|linux|python|java|golang|\.net"
    r"|terraform|it)"
)
_FIELD = (
    rf"(?:{_TECH}|platform|infrastructure|software|data|network|security|systems|solutions|web"
    r"|site|reliability|backend|frontend|full[ -]stack|qa)"
)
_SENIORITY = r"(?:senior|lead|principal|junior|staff|mid-level)"
_DESCRIBED = (
    rf"(?:(?:{_FIELD}|{_SENIORITY}|{_ENGINEER}|(?:full|part)[ -]time|hybrid|remote|salaried),? )"
    r"{0,5}"
)

# --- the advert's labels ---------------------------------------------------------

_START = r"(?:^|[|,;.(] ?)"
_LABEL = (
    r"(?:\b(?:contract|employment|job|position|role|engagement|work) types?"
    rf"|{_START}(?:types?|employment(?: status| basis)?|status|tenure|basis|position|role))"
)
_COLON = r"(?: ?: ?| ?- | -)"
# The answer, then nothing, a figure, or (where a board runs its lines together) another label.
_LABEL_RE = re.compile(
    rf"{_LABEL}{_COLON}(?:(?:full|part)[ -]time\W{{1,3}}(?:and )?)?(?:{_MONTHS} )?"
    rf"(?P<answer>{_ANSWER}(?:(?:, ?| and ){_ANSWER})*)(?: {_JOB})?\b"
    r"(?! (?:hours|type|length|duration)\b)(?:" + _THEN + r"|(?= (?:£|\d|[a-z]+(?: [a-z]+)?:)))"
)
_CONTRACT_LABEL_RE = re.compile(
    rf"{_START}(?:initial )?contract(?: (?:length|duration|term))?{_COLON}(?:initial )?"
    rf"(?:(?P<permanent>{_PERM}\b)|{_MONTHS})"
)
_LABEL_ALONE_RE = re.compile(rf"(?:{_LABEL}|contract)\W*")
_ANSWER_LINE_RE = re.compile(rf"(?:(?:full|part)[ -]time\W{{1,3}})?{_ANSWER}\b")

# --- statements about this role --------------------------------------------------

# Most of an advert has none of these, and isn't worth the patterns below.
_RELEVANT_RE = re.compile(r"perm|contract|ftc|fixed|freelance|temp|ir35|rate|£")
_AGENCY_RE = re.compile(r"\b(?:employment|recruitment) (?:agency|business)\b")
# Before an offer of either, it's somebody else's role.
_ELSEWHERE_RE = re.compile(r"\b(?:experience|background|worked|previous|prior)\b[^,]{0,40}$")
_OFFER_RE = re.compile(
    rf"\b{_EITHER}\b(?={_END}| (?:(?:{_JOB}|basis|considered|available|welcome|options?)\b))"
)
_THIS_ROLE_IS = (
    r"\b(?:this|(?:this|the) (?:role|position|job|vacancy|post|opportunity)) (?:is|will be) "
)
# How a phrase about this role begins; anywhere else it may be about the product or a customer.
_OPENING = (
    rf"(?:{_START}| - |{_THIS_ROLE_IS}|\bit(?:'s| is) |\boffer this as |\bopportunity for )"
    r"(?:(?:an?|this|our|new|exciting|initial|offered as an?) )*"
)
# Only before a role: a firm also offers its customers 12 month contracts.
_WE_OFFER = (
    r"(?:\b(?:we|we're|we are|client is) (?:have|offer|offering|hiring|recruiting|seeking"
    r"|looking for|recruiting for) |\b(?:you|you'll|you will) (?:get|receive|be offered) )"
    r"(?:(?:an?|new|exciting) )*"
)
_TERM = (
    rf"{_MONTHS} (?:(?:initial|rolling|renewable|extendable|temporary|maternity cover|{_IR35}) )*"
    r"(?:fixed[ -]term(?: maternity cover)?(?: contract)?|ftc|contract)"
)
_ON_A = r"(?:^|\bus |\bis |\brole |\bposition |\bpost )(?:offered |working |join us )?on an? "


def _role_re(words: str) -> str:
    """`words` said of this role: "this is a contract role", "the role is contract"."""
    return "|".join(
        (
            rf"(?:{_OPENING}|{_WE_OFFER}){_DESCRIBED}{words},? "
            rf"{_DESCRIBED}(?:{_JOB}|{_ENGINEER}){_THEN}",
            rf"{_THIS_ROLE_IS}(?:an? )?{_DESCRIBED}{words}{_THEN}",
            rf"{_ON_A}{_DESCRIBED}{words},? {_DESCRIBED}basis\b",
            rf"^(?:offered|working) on an? {_DESCRIBED}{words} basis\b",
        )
    )


_PERMANENT_RE = re.compile(
    "|".join(
        (
            _role_re(_PERM),
            rf"(?:^|\bus )as an? {_PERM} (?:employee|member)\b",
            rf"{_START}(?:full|part)[ -]time\W{{1,3}}(?:and )?{_PERM}{_END}",
            rf"(?:{_START}| - ){_PERM}\W{{1,3}}(?:and )?(?:full|part)[ -]time{_END}",
            # One item of a list, unless the list is of the kinds of work there are.
            rf"(?:^|, |\(|/ ?|- ){_PERM}(?=$|[,)/]| -)(?!, (?:or|and|{_CONTRACT})\b)",
        )
    )
)
_CONTRACT_RE = re.compile(
    "|".join(
        (
            _role_re(_CONTRACT),
            rf"(?:{_OPENING}|\b(?:role|position) or an? ){_TERM}{_THEN}"
            r"(?!.*\b(?:customer|tenant|subscriber|member))",
            rf"{_OPENING}fixed[ -]term contract{_THEN}",
            rf"{_START}(?:an? )?initial contract (?:of|for) {_MONTHS}",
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
            rf"\b{_ENGINEER}(?: needed| required)? (?:for|on) an? (?:initial )?{_TERM}{_END}",
            r"^(?:an? )?(?:(?:competitive|excellent|good|great|market) )?(?:day|daily)[ -]rate\b"
            r"(?=$|[,:(]| -| (?:of |up to )?£| negotiable)",
            rf"(?:{_START}| - |\brole is |\bday ){_IR35}(?:{_END}| contract$)",
            rf"(?:^|[|(] ?| - |^(?:day )?(?:rate|salary|pay)\W{{1,3}}(?:up to )?){_DAY_PAY}"
            r"(?=$|[,.()/|]| -| (?:via|inside|outside|umbrella|ltd|paye|plus|doe|negotiable)\b)",
        )
    )
)
_ANNUAL_RE = re.compile(r"\bper annum\b|\bp\.a\b|£\d{2,3}k\b|£\d{2,3},\d{3}\b")
_BY_THE_DAY_RE = re.compile(r"\b(?:a|per) day\b")

# --- titles ------------------------------------------------------------------------


def _title_re(words: str) -> re.Pattern[str]:
    """`words` set apart in a title, or beside the job's name. Elsewhere they can be the
    trade itself ("Contract Manager", "Permanent Way Engineer")."""
    return re.compile(
        rf"^{words}(?:$|\||:| -)|(?:[(\[|,/:]| -) ?{words}(?=$| ?[()\]|,/:]| -)"
        rf"|(?:^|\b{_TECH} ){words} (?:(?:{_FIELD}|{_SENIORITY}) )+{_ENGINEER}\b"
        rf"|^{words} (?:(?:{_SENIORITY}|{_FIELD}) )*{_TECH} (?:{_FIELD} )*"
        r"(?:consultant|lead|specialist)\b"
        rf"|\b(?:{_ENGINEER}|{_TECH}) {words}$"
    )


_TITLE_PERMANENT_RE = _title_re(_PERM)
_TITLE_CONTRACT_RE = _title_re(_CONTRACT)
_TITLE_COVER_RE = re.compile(r"\b(?:maternity|paternity) cover\b")
_TITLE_TERM_RE = re.compile(rf"\b{_TERM}{_THEN}|\bfixed[ -]term(?: contract)?{_END}|\bftc$")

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
            or _TITLE_TERM_RE.search(title)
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
    line = re.sub(r"\b(?:e\.g|i\.e)\.", "such as", line.replace("*", " ").replace("\u2022", "|"))
    line = _NOT_RE.sub("", " ".join(line.split()))
    line = _MAYBE_LATER_RE.sub("", line)
    # A permanent job's contract isn't contract work.
    return re.sub(rf"\b{_PERM} contract\b(?: role\b)?", "permanent role", line).strip()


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
    lists = [re.split(r" ?\| ?", line) for line in lines]
    return any(
        "contract" in facts and any(re.match(rf"(?:£\d|{_FACT}$)", fact) for fact in facts)
        for facts in (*lists, *pairwise(lines))
    )


def _hinted(clauses: list[str]) -> bool:
    if any(_ANNUAL_RE.search(clause) for clause in clauses):
        return False
    return _stated(_HINT_RE, clauses)


def _said(permanent: object, contract: object) -> str | None:
    if permanent and contract:
        return "both"
    return "permanent" if permanent else "contract" if contract else None
