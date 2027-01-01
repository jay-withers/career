"""Whether a listing says it is permanent or contract work, read from its board and its words."""

from __future__ import annotations

import re

from .model import JobListing

_BOARD_CONTRACT_RE = re.compile(r"\b(?:contract(?:or)?|temp(?:orary)?)\b")
_BY_THE_DAY_RE = re.compile(r"\b(?:a|per) day\b")
_BOARD_PERMANENT_RE = re.compile(r"\bpermanent\b")

_MONTHS = r"(?:\d+|one|two|three|four|six|nine|twelve|eighteen)\+?[\s-]*(?:month|week)s?\b"
_ONE_OFF = r"(?:role|position|job|vacancy|post|assignment|opportunity)"
# A label ("Job types: Full-time, ..."), up to the answer, which may be on the next line.
_LABEL = r"\b(?:types?|employment|tenure|position)\s*[:;-]\s*(?:(?:full|part)[\s-]time\W{1,3})?"

_CONTRACT_RE = re.compile(
    "|".join(
        (
            _MONTHS
            + r"[\s-]+(?:(?:initial|rolling|renewable|temporary|(?:inside|outside) ir35)[\s-]+)*"
            + r"contract\b(?!\s+(?:manage|negotiat|notice|review))",
            r"\bcontract\s*(?:(?:length|duration)\s*:?|[:(-]|for)\s*(?:initial\s+)?"
            + _MONTHS
            + r"(?!\s+(?:notice|probation))",
            r"(?<!smart )\bcontract " + _ONE_OFF + r"\b",
            r"\bcontract basis\b",
            r"\b(?:day|daily)[\s-]rate\b",
            r"\b(?:inside|outside)\s+(?:of\s+)?ir35\b",
            r"\bir35\s*(?:status)?\s*[:(-]\s*(?:inside|outside)\b",
            # Not a fixed-term deposit, or what a bank's advert calls its products.
            r"\bfixed[\s-]term\b(?!\s+(?:deposit|rate|mortgage|bond|saving|loan|and perm))",
            # Not "the FTC", the American regulator.
            r"(?<!the )\bftc\b",
            r"\btemp(?:orary)? (?:contract|" + _ONE_OFF + r")\b",
            _LABEL + r"(?:contract|temp(?:orary)?)\b(?!\s+(?:manage|negotiat|test))",
        )
    )
)

_PERMANENT_RE = re.compile(
    "|".join(
        (
            r"\bperm(?:anent)? (?:full[\s-]time )?"
            r"(?:employment|engineer|hire|" + _ONE_OFF + r")\b",
            r"\b(?:offered|employed|role|position)\b[^.;|]{0,15}\bpermanent basis\b",
            r"\b(?:full|part)[\s-]time\W{1,3}(?:and )?perm(?:anent)?\b",
            r"\bperm(?:anent)?\W{1,3}(?:and )?(?:full|part)[\s-]time\b",
            _LABEL + r"perm(?:anent)?\b",
            r"\bcontract\s*[:-]\s*perm(?:anent)?\b",
            r"(?:^|[|;.\u2022])\s*perm(?:anent)?\s*(?:$|[|;,.\u2022])",
        )
    )
)
_PERMANENT_CONTRACT_RE = re.compile(r"\bperm(?:anent)? contract\b")
_CONTRACT_WORDS = r"(?:contract|fixed[\s-]term|ftc|temp(?:orary)?)"
# Not "permanent or contract roles", how an agency describes itself, nor other uses of the words.
_EITHER_RE = re.compile(
    rf"\b(?:perm(?:anent)?(?: or |\s*[/,]\s*){_CONTRACT_WORDS}"
    rf"|{_CONTRACT_WORDS}(?: or |\s*[/,]\s*|[\s-]to[\s-])perm(?:anent)?)\b"
    r"(?! (?:roles|jobs|positions|vacancies|staff|workers|employees|recruit"
    r"|disab|manage|negotiat|test))"
)
# A contract that may become permanent is still a contract.
_MAYBE_LATER_RE = re.compile(
    r"\b(?:possibility|potential|chance|option|scope|view to|lead(?:ing)? to|become)"
    r"(?: \w+){0,3} perm(?:anent)?\b"
)
_NOT_RE = re.compile(
    rf"\b(?:not|no|non|isn['\u2019]t)[\s-]+(?:an? )?"
    rf"(?:perm(?:anent)?|{_CONTRACT_WORDS}|day[\s-]rate)\b(?: {_ONE_OFF}\b)?"
)


def _title_re(words: str, other_trades: str) -> re.Pattern[str]:
    """`words` set apart in a title, or beside the job's name. Elsewhere they can be the
    trade itself ("Contract Manager", "Permanent Way Engineer")."""
    job = r"(?:engineer|developer|architect|programmer|sre)"
    return re.compile(
        rf"(?:^|[(\[|,/:]|\s-)\s*{words}\s*(?:$|[)\]|,/:]|-\s)"
        rf"|^{words} (?!{other_trades})(?:[^\s(|,]+ ){{1,4}}{job}\b"
        rf"|\b(?:{job}|devops|platform|cloud) {words}$"
    )


_TITLE_CONTRACT_RE = _title_re(
    r"(?:contract(?:or)?|temp(?:orary)?)",
    r"admin|commercial|complian|law|manage|negotiat|performance|review|support|test|works",
)
_TITLE_COVER_RE = re.compile(r"\b(?:maternity|paternity) cover\b")
_TITLE_PERMANENT_RE = _title_re(r"perm(?:anent)?", r"way|recruit|placement")


def contract_type(listing: JobListing) -> str | None:
    """Which of "permanent", "contract" (any fixed term) or "both" it says, or None.

    An offer of either wins, then the board's own field, then the title, then the advert.
    """
    title, text = _plain(listing.title), _plain(listing.description)
    if _EITHER_RE.search(f"{title}; {text}"):
        return "both"
    extensions = listing.raw_payload.get("detected_extensions") or {}
    board = str(extensions.get("schedule_type") or "").lower()
    if said := _said(_BOARD_PERMANENT_RE.search(board), _BOARD_CONTRACT_RE.search(board)):
        return said
    if said := _said(
        _TITLE_PERMANENT_RE.search(title) or _PERMANENT_RE.search(title),
        _TITLE_CONTRACT_RE.search(title)
        or _TITLE_COVER_RE.search(title)
        or _CONTRACT_RE.search(title),
    ):
        return said
    if said := _said(_PERMANENT_RE.search(text), _CONTRACT_RE.search(text)):
        return said
    return "contract" if _BY_THE_DAY_RE.search(str(extensions.get("salary") or "")) else None


def _plain(text: str) -> str:
    """Lowercased, with one kind of dash and each new line kept apart as "; ",
    less what it says it isn't, or may become."""
    lines = re.sub(r"[\u2010-\u2015]", "-", text.lower()).splitlines()
    said = "; ".join(" ".join(line.replace("*", " ").split()) for line in lines)
    said = _MAYBE_LATER_RE.sub("", _NOT_RE.sub("", said))
    # A permanent job's contract isn't contract work.
    return _PERMANENT_CONTRACT_RE.sub("permanent role", said)


def _said(permanent: object, contract: object) -> str | None:
    if permanent and contract:
        return "both"
    return "permanent" if permanent else "contract" if contract else None
