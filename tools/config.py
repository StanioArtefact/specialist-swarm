"""
User search criteria: model, validation, local persistence (`criteria.json`,
git-ignored) and interactive collection in the terminal.

No LLM here: it is a form. Criteria hold no identity data (no name, email or
phone number).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Callable

CRITERIA_PATH = Path("criteria.json")

CONTRACT_TYPES = {"CDI", "CDD", "freelance", "stage", "alternance"}
SENIORITY_LEVELS = {"junior", "mid", "senior", "lead", "manager"}


class ConfigError(ValueError):
    pass


@dataclass
class Criteria:
    roles: list[str]
    seniority: str
    locations: list[str]
    remote_ok: bool = True
    mobility: str = ""                  # e.g. "Ile-de-France", "national"
    contract_types: list[str] = field(default_factory=lambda: ["CDI"])
    min_salary_eur: int | None = None   # gross annual
    preferred_sectors: list[str] = field(default_factory=list)
    excluded_sectors: list[str] = field(default_factory=list)
    excluded_employers: list[str] = field(default_factory=list)
    dealbreakers: list[str] = field(default_factory=list)
    languages: list[str] = field(default_factory=lambda: ["French"])
    max_dossiers: int = 10
    min_score: int = 70                 # Sorter threshold
    max_age_days: int = 30              # max job posting age
    jobspy_enabled: bool = False        # disabled by default

    def validate(self) -> "Criteria":
        if not self.roles:
            raise ConfigError("At least one target role is required.")
        if self.seniority not in SENIORITY_LEVELS:
            raise ConfigError(f"Invalid seniority. Valid values: {sorted(SENIORITY_LEVELS)}.")
        if not self.locations and not self.remote_ok:
            raise ConfigError("Provide a location or accept remote work.")
        bad = set(self.contract_types) - CONTRACT_TYPES
        if bad or not self.contract_types:
            raise ConfigError(f"Invalid contract types: {sorted(bad)}. Valid: {sorted(CONTRACT_TYPES)}.")
        if self.min_salary_eur is not None and self.min_salary_eur < 0:
            raise ConfigError("Minimum salary cannot be negative.")
        if not 1 <= self.max_dossiers <= 50:
            raise ConfigError("max_dossiers must be between 1 and 50.")
        if not 0 <= self.min_score <= 100:
            raise ConfigError("min_score must be between 0 and 100.")
        if self.max_age_days < 1:
            raise ConfigError("max_age_days must be >= 1.")
        return self

    # -- persistence ---------------------------------------------------------

    def save(self, path: Path | str = CRITERIA_PATH) -> None:
        self.validate()
        Path(path).write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), "utf-8")

    @classmethod
    def load(cls, path: Path | str = CRITERIA_PATH) -> "Criteria":
        path = Path(path)
        if not path.exists():
            raise ConfigError(f"{path} not found: run the criteria collection first.")
        raw = json.loads(path.read_text("utf-8"))
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in raw.items() if k in known}).validate()


# ----------------------------------------------------------- collection (CLI)

JOBSPY_WARNING = (
    "These sites forbid scraping in their terms of use; "
    "the main risk is being blocked from access."
)


def _split(text: str) -> list[str]:
    return [p.strip() for p in text.split(",") if p.strip()]


def collect_interactive(
    ask: Callable[[str], str] = input,
    say: Callable[[str], None] = print,
) -> Criteria:
    """Ask the startup questions. `ask`/`say` are injectable for tests."""

    def text(label: str, default: str = "") -> str:
        suffix = f" [{default}]" if default else ""
        return ask(f"{label}{suffix} : ").strip() or default

    def yes_no(label: str, default: bool) -> bool:
        d = "Y/n" if default else "y/N"
        answer = ask(f"{label} ({d}) : ").strip().lower()
        return default if not answer else answer in {"y", "yes"}

    def integer(label: str, default: int | None) -> int | None:
        raw = text(label, "" if default is None else str(default))
        return int(raw) if raw else None

    say("== Search criteria (comma-separated for several values) ==")
    c = Criteria(
        roles=_split(text("Target role(s)")),
        seniority=text(f"Seniority {sorted(SENIORITY_LEVELS)}", "mid"),
        locations=_split(text("Location(s)")),
        remote_ok=yes_no("Remote work accepted?", True),
        mobility=text("Mobility (e.g. Ile-de-France, national)"),
        contract_types=_split(text(f"Contract type(s) {sorted(CONTRACT_TYPES)}", "CDI")),
        min_salary_eur=integer("Minimum gross annual salary in EUR (empty = none)", None),
        preferred_sectors=_split(text("Preferred sectors")),
        excluded_sectors=_split(text("Excluded sectors")),
        excluded_employers=_split(text("Excluded employers")),
        dealbreakers=_split(text("Dealbreakers")),
        languages=_split(text("Languages", "French")),
        max_dossiers=integer("Max applications per run", 10) or 10,
    )

    say(f"\nJobSpy module (LinkedIn, Indeed) - disabled by default.\nWarning: {JOBSPY_WARNING}")
    c.jobspy_enabled = yes_no("I read the warning and enable JobSpy?", False)

    return c.validate()
