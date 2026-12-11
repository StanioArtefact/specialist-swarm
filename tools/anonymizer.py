"""
CV anonymizer: replaces personal identifiers with placeholders before any text
leaves the machine, and restores them locally afterwards.

Placeholders: [NAME], [EMAIL], [PHONE], [ADDRESS], [URL], [BIRTHDATE], [ID].
When a CV holds several distinct values of one kind they are numbered
([EMAIL], [EMAIL_2], ...). The same value always gets the same placeholder.

Safety properties:
- Fail closed: after redaction the text is re-checked with `assert_no_pii`;
  if anything survives, `PIIDetected` is raised and nothing may be sent.
- The placeholder -> real value mapping is sensitive. It is never printed,
  never part of `repr`, and it is persisted only through the encrypted vault
  (`save_mapping` / `load_mapping`).

Names: a name cannot be detected reliably by patterns, so the user's own name
variants must be passed as `known_identity`. The full name, the reversed
order and each capitalized token (3+ characters, case-sensitive) are
redacted. Tokens are matched case-sensitively to limit damage to ordinary
words ("Long", "Art").

stdlib only, apart from the vault integration.
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable

from tools.pii_check import (
    _BIRTH,
    _EMAIL,
    _NOT_A_CITY,
    _PHONE_FR,
    _PHONE_INTL,
    _POSTCODE_CITY,
    _PROFILE_URL,
    _RESERVED_DOMAINS,
    _SSN_FR,
    _STREET,
    _STREET_EN,
    assert_no_pii,
)

# A street pattern only matches "12 rue"; also take the street name up to a separator.
_STREET_FULL = re.compile(_STREET.pattern + r"[^\n,;|]*", re.IGNORECASE)

# "Born on 12 May 1985", "Nee le 12 mai 1985": the label match alone would leave
# the month and year in clear text, so extend it over a spelled-out month and year.
_MONTHS = (
    "janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|septembre|octobre|novembre|d[ée]cembre|"
    "january|february|march|april|may|june|july|august|september|october|november|december"
)
_BIRTH_FULL = re.compile(_BIRTH.pattern + rf"(?:\s+(?:{_MONTHS}))?(?:\s+\d{{4}})?", re.IGNORECASE)

IDENTITY_KIND = "identity_map"


class Anonymizer:
    """Stateful anonymizer: keeps placeholders consistent across documents."""

    def __init__(self, known_identity: Iterable[str] = ()) -> None:
        self._identity = [n.strip() for n in known_identity if n and n.strip()]
        self._by_value: dict[tuple[str, str], str] = {}   # (kind, value) -> placeholder
        self._mapping: dict[str, str] = {}                # placeholder -> value

    # -- state ---------------------------------------------------------------

    @property
    def mapping(self) -> dict[str, str]:
        """Placeholder -> real value. Sensitive: store only via the vault."""
        return dict(self._mapping)

    @classmethod
    def from_mapping(cls, mapping: dict[str, str], known_identity: Iterable[str] = ()) -> "Anonymizer":
        a = cls(known_identity)
        a._mapping = dict(mapping)
        for ph, value in mapping.items():
            m = re.fullmatch(r"\[([A-Z]+)(?:_\d+)?\]", ph)
            if m:
                a._by_value[(m.group(1), value)] = ph
        return a

    def __repr__(self) -> str:  # never expose values
        return f"Anonymizer(placeholders={len(self._mapping)})"

    # -- anonymize -------------------------------------------------------------

    def anonymize(self, text: str) -> str:
        """Redact identifiers in `text`. Raises PIIDetected if any survive."""
        out = text
        out = self._sub(_BIRTH_FULL, "BIRTHDATE", out)
        out = self._sub(_SSN_FR, "ID", out)
        out = self._sub(_EMAIL, "EMAIL", out, keep=lambda m: m.group(1).lower() in _RESERVED_DOMAINS)
        out = self._sub(_PROFILE_URL, "URL", out)
        out = self._sub(_PHONE_FR, "PHONE", out)
        out = self._sub(_PHONE_INTL, "PHONE", out)
        out = self._sub(_STREET_FULL, "ADDRESS", out)
        out = self._sub(_STREET_EN, "ADDRESS", out)
        out = self._sub(_POSTCODE_CITY, "ADDRESS", out, keep=lambda m: m.group(1).lower() in _NOT_A_CITY)
        out = self._redact_names(out)
        assert_no_pii(out, self._full_names())  # fail closed
        return out

    def anonymize_json(self, obj: Any) -> Any:
        """Anonymize every string in a nested structure (e.g. the master CV)."""
        if isinstance(obj, str):
            return self.anonymize(obj)
        if isinstance(obj, list):
            return [self.anonymize_json(x) for x in obj]
        if isinstance(obj, dict):
            return {k: self.anonymize_json(v) for k, v in obj.items()}
        return obj

    # -- restore ---------------------------------------------------------------

    def restore(self, text: str) -> str:
        """Put the real values back (local use only, for the final document)."""
        for placeholder, value in self._mapping.items():
            text = text.replace(placeholder, value)
        return text

    # -- internals ---------------------------------------------------------------

    def _placeholder(self, kind: str, value: str) -> str:
        key = (kind, value)
        if key in self._by_value:
            return self._by_value[key]
        n = sum(1 for (k, _v) in self._by_value if k == kind) + 1
        ph = f"[{kind}]" if n == 1 else f"[{kind}_{n}]"
        self._by_value[key] = ph
        self._mapping[ph] = value
        return ph

    def _sub(self, pattern: re.Pattern, kind: str, text: str, keep=None) -> str:
        def repl(m: re.Match) -> str:
            if keep and keep(m):
                return m.group(0)
            return self._placeholder(kind, m.group(0).strip())

        return pattern.sub(repl, text)

    def _full_names(self) -> list[str]:
        names = []
        for n in self._identity:
            names.append(n)
            parts = n.split()
            if len(parts) > 1:
                names.append(" ".join(reversed(parts)))
        return names

    def _redact_names(self, text: str) -> str:
        for name in sorted(self._full_names(), key=len, reverse=True):
            text = re.sub(
                r"(?<!\w)" + re.escape(name) + r"(?!\w)",
                lambda m: self._placeholder("NAME", m.group(0)),
                text,
                flags=re.IGNORECASE,
            )
        tokens = {t for n in self._identity for t in n.split() if len(t) >= 3}
        for token in sorted(tokens, key=len, reverse=True):
            text = re.sub(
                r"(?<!\w)" + re.escape(token) + r"(?!\w)",
                lambda m: self._placeholder("NAME", m.group(0)),
                text,
            )
        return text


# ---------------------------------------------------------------- vault storage

def save_mapping(vault, anonymizer: Anonymizer, ttl_days: int = 90) -> str:
    """Store the placeholder mapping, encrypted, in the vault. Returns its id."""
    data = json.dumps(anonymizer.mapping).encode()
    return vault.put(data, IDENTITY_KIND, ttl_days=ttl_days)


def load_mapping(vault, item_id: str, known_identity: Iterable[str] = ()) -> Anonymizer:
    return Anonymizer.from_mapping(json.loads(vault.get(item_id)), known_identity)
