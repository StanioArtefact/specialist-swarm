"""
Heuristic detector for personal identifiers in CV text.

Used in two places:
- as a runtime gate in the runner: nothing leaves the machine if `assert_no_pii`
  fails on the text about to be sent to an API;
- by the Claude Code hook `.claude/hooks/check_pii.py`, which blocks writing
  CV-like content with identifiers into the repository.

Findings report only the KIND and the LINE of a match, never the matched text,
so that the check itself cannot leak personal data into logs or error messages.

Limits: this is a pattern-based check. It cannot recognise an arbitrary name.
To catch names, pass the user's own identity strings as `known_identity`.
Standard placeholders (`[NAME]`, `[EMAIL]`, ...) and reserved example domains
(example.com/org/net) are not flagged.

stdlib only: the hook runs it without the project virtualenv.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

PLACEHOLDER_KINDS = ("NAME", "EMAIL", "PHONE", "ADDRESS", "URL", "BIRTHDATE", "ID")
# [EMAIL], [EMAIL_2], ...: numbered when the CV holds several distinct values.
_PLACEHOLDER_RE = re.compile(r"\[(?:" + "|".join(PLACEHOLDER_KINDS) + r")(?:_\d+)?\]")

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
_RESERVED_DOMAINS = {"example.com", "example.org", "example.net"}

_PHONE_FR = re.compile(r"(?<![\d.])(?:(?:\+|00)33[\s.-]?|0)[1-9](?:[\s.-]?\d{2}){4}(?![\d])")
_PHONE_INTL = re.compile(r"(?<![\w+])\+\d{1,3}[\s.-]?\(?\d{1,4}\)?(?:[\s.-]?\d{2,4}){2,4}(?!\d)")

_STREET = re.compile(
    r"\b\d{1,3}(?:\s?(?:bis|ter))?,?\s+(?:rue|avenue|av\.|boulevard|bd|chemin|impasse|place|"
    r"all[ée]e|quai|route|cours)\b",
    re.IGNORECASE,
)
# English order: number, street name, street type ("221 Baker Street")
_STREET_EN = re.compile(r"\b\d{1,4}\s+(?:[A-Za-z]+\s+){1,2}(?:street|road|avenue)\b", re.IGNORECASE)
_POSTCODE_CITY = re.compile(r"\b(?:0[1-9]|[1-8]\d|9[0-5])\d{3}\s+([A-ZÉÈ][\w'’-]+)")
_NOT_A_CITY = {"euros", "eur", "users", "utilisateurs", "clients", "records", "rows", "lignes", "requêtes"}

_PROFILE_URL = re.compile(
    r"(?:https?://)?(?:www\.)?(?:linkedin\.com/(?:in|pub)/|github\.com/|gitlab\.com/|"
    r"twitter\.com/|x\.com/|facebook\.com/|instagram\.com/)[\w.%-]+",
    re.IGNORECASE,
)
_SSN_FR = re.compile(r"(?<!\d)[12][\s.]?\d{2}[\s.]?(?:0[1-9]|1[0-2])[\s.]?\d{2}[\s.]?\d{3}[\s.]?\d{3}(?:[\s.]?\d{2})?(?!\d)")
_BIRTH = re.compile(
    r"(?:n[ée]e?\s+le|date\s+de\s+naissance|date\s+of\s+birth|born\s+on|\bDOB\b)\s*:?\s*\S+",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Finding:
    kind: str
    line: int  # 1-based. The matched text is deliberately not stored.


class PIIDetected(Exception):
    """Raised when personal identifiers are found. Never includes the text."""

    def __init__(self, findings: list[Finding]) -> None:
        self.findings = findings
        summary = ", ".join(f"{f.kind}@line {f.line}" for f in findings)
        super().__init__(f"Personal identifiers detected: {summary}")


def _scrub_placeholders(line: str) -> str:
    return _PLACEHOLDER_RE.sub(" ", line)


def find_pii(text: str, known_identity: Iterable[str] = ()) -> list[Finding]:
    """Return findings (kind + line number only) for personal identifiers in `text`."""
    names = [n.strip() for n in known_identity if n and n.strip()]
    name_res = [re.compile(r"(?<!\w)" + re.escape(n) + r"(?!\w)", re.IGNORECASE) for n in names]

    findings: list[Finding] = []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = _scrub_placeholders(raw)

        for m in _EMAIL.finditer(line):
            if m.group(1).lower() not in _RESERVED_DOMAINS:
                findings.append(Finding("email", lineno))
        if _PHONE_FR.search(line) or _PHONE_INTL.search(line):
            findings.append(Finding("phone", lineno))
        if _STREET.search(line) or _STREET_EN.search(line):
            findings.append(Finding("address", lineno))
        for m in _POSTCODE_CITY.finditer(line):
            if m.group(1).lower() not in _NOT_A_CITY:
                findings.append(Finding("address", lineno))
        if _PROFILE_URL.search(line):
            findings.append(Finding("profile_url", lineno))
        if _SSN_FR.search(line):
            findings.append(Finding("national_id", lineno))
        if _BIRTH.search(line):
            findings.append(Finding("birth_date", lineno))
        if any(r.search(line) for r in name_res):
            findings.append(Finding("known_identity", lineno))

    # de-duplicate while keeping order
    return list(dict.fromkeys(findings))


def assert_no_pii(text: str, known_identity: Iterable[str] = ()) -> None:
    """Raise PIIDetected if `text` contains personal identifiers."""
    findings = find_pii(text, known_identity)
    if findings:
        raise PIIDetected(findings)
