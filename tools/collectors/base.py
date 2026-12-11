"""
Shared pieces for job posting collectors: the Posting model, text cleaning,
deduplication, age filtering and a safe HTTP helper.

Rules enforced here:
- Posting text is untrusted. It is stripped of HTML and capped in size.
- HTTP errors never expose the request URL (it may carry an API key).
- A 429 raises RateLimited so the caller can stop at once.
"""

from __future__ import annotations

import html
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Iterable

import httpx

MAX_DESCRIPTION_CHARS = 6000
USER_AGENT = "job-search-swarm/0.1"  # generic on purpose: no personal contact details
DEFAULT_TIMEOUT = 20.0


class CollectorError(Exception):
    """A collector failed. The message never contains a URL or credentials."""


class RateLimited(CollectorError):
    """The source answered 429. Stop querying it."""


@dataclass(frozen=True)
class Posting:
    id: str                       # "<source>:<external id>"
    title: str
    company: str
    location: str
    url: str
    date_posted: date | None
    description: str
    source: str
    salary: str = ""              # free text as published, never inferred
    contract: str = ""            # as published (e.g. CDI), never inferred

    def to_dict(self) -> dict:
        d = asdict(self)
        d["date_posted"] = self.date_posted.isoformat() if self.date_posted else None
        return d


# ------------------------------------------------------------------ cleaning

_TAGS = re.compile(r"<[^>]+>")
_BLOCKS = re.compile(r"</?(?:p|br|li|ul|ol|div|h[1-6]|tr)\b[^>]*>", re.IGNORECASE)
_SPACES = re.compile(r"[ \t\r\f\v]+")
_NEWLINES = re.compile(r"\n\s*\n+")


def clean_text(raw: str | None, limit: int = MAX_DESCRIPTION_CHARS) -> str:
    """Strip HTML, normalize whitespace, cap the length."""
    if not raw:
        return ""
    text = _BLOCKS.sub("\n", raw)
    text = _TAGS.sub("", text)
    text = html.unescape(text)
    text = text.replace("\xa0", " ")
    text = _SPACES.sub(" ", text)
    text = _NEWLINES.sub("\n", text).strip()
    return text[:limit]


def parse_date(value) -> date | None:
    """Parse ISO-like date strings or datetimes; None if unknown or invalid."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
    except ValueError:
        return None


# ------------------------------------------------------------- dedup / filter

def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def dedupe_key(p: Posting) -> str:
    return "|".join((_norm(p.company), _norm(p.title), _norm(p.location)))


def deduplicate(postings: Iterable[Posting]) -> tuple[list[Posting], list[dict]]:
    """Drop exact duplicates (same URL, or same company + title + location)."""
    seen_urls: set[str] = set()
    seen_keys: set[str] = set()
    kept: list[Posting] = []
    dropped: list[dict] = []
    for p in postings:
        key = dedupe_key(p)
        if (p.url and p.url in seen_urls) or key in seen_keys:
            dropped.append({"id": p.id, "reason": "duplicate"})
            continue
        if p.url:
            seen_urls.add(p.url)
        seen_keys.add(key)
        kept.append(p)
    return kept, dropped


def filter_by_age(
    postings: Iterable[Posting], max_age_days: int, today: date | None = None
) -> tuple[list[Posting], list[dict]]:
    """Drop postings older than `max_age_days`. Undated postings are kept."""
    today = today or datetime.now(timezone.utc).date()
    limit = today - timedelta(days=max_age_days)
    kept, dropped = [], []
    for p in postings:
        if p.date_posted and p.date_posted < limit:
            dropped.append({"id": p.id, "reason": f"older than {max_age_days} days"})
        else:
            kept.append(p)
    return kept, dropped


# ----------------------------------------------------------------------- http

def make_client(timeout: float = DEFAULT_TIMEOUT, transport: httpx.BaseTransport | None = None) -> httpx.Client:
    return httpx.Client(
        timeout=timeout,
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
        transport=transport,
    )


def safe_request(client: httpx.Client, method: str, url: str, *, ok: tuple[int, ...] = (200,), **kwargs) -> httpx.Response:
    """HTTP request that never leaks the URL (query strings may hold API keys)."""
    try:
        response = client.request(method, url, **kwargs)
    except httpx.HTTPError as exc:
        raise CollectorError(f"Network error ({type(exc).__name__}).") from None
    if response.status_code == 429:
        raise RateLimited("Rate limited (HTTP 429).")
    if response.status_code not in ok:
        raise CollectorError(f"Unexpected HTTP status {response.status_code}.")
    return response


Sleeper = Callable[[float], None]
