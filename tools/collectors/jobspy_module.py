"""
JobSpy collector (LinkedIn, Indeed). DISABLED by default.

These sites forbid scraping in their terms of use; the main risk is losing
access. Safeguards, all enforced in code:
- refuses to run unless `criteria.jobspy_enabled` is True (the user accepted
  the warning in the criteria collection);
- guest mode only: this module never accepts or reads any credentials;
- low volume: at most MAX_QUERIES queries of RESULTS_PER_QUERY results;
- a pause between queries;
- stops at the FIRST error, and treats any 429 as RateLimited.

`jobspy` is an optional dependency (`uv add python-jobspy`), imported lazily.
Its column names (title, company, location, job_url, date_posted, description,
min_amount, max_amount, currency, job_type, site, id) are from recollection
and read defensively; verify against the installed version.
"""

from __future__ import annotations

import hashlib
import time
from typing import Callable

from tools.collectors.base import CollectorError, Posting, RateLimited, Sleeper, clean_text, parse_date
from tools.config import Criteria

MAX_QUERIES = 3
RESULTS_PER_QUERY = 15
PAUSE_SECONDS = 8.0
SITES = ["linkedin", "indeed"]

Scraper = Callable[..., list[dict]]


def _default_scraper(**kwargs) -> list[dict]:
    try:
        from jobspy import scrape_jobs
    except ImportError:
        raise CollectorError("python-jobspy is not installed (uv add python-jobspy).") from None
    return scrape_jobs(**kwargs).to_dict("records")


def _clean(value) -> str:
    return "" if value is None or value != value else str(value)  # NaN != NaN


def parse_row(row: dict) -> Posting:
    url = _clean(row.get("job_url"))
    ext = _clean(row.get("id")) or url
    lo, hi, cur = _clean(row.get("min_amount")), _clean(row.get("max_amount")), _clean(row.get("currency"))
    return Posting(
        id="jobspy:" + hashlib.sha1(ext.encode()).hexdigest()[:16],
        title=clean_text(_clean(row.get("title")), 300),
        company=clean_text(_clean(row.get("company")), 200),
        location=clean_text(_clean(row.get("location")), 200),
        url=url,
        date_posted=parse_date(_clean(row.get("date_posted")) or None),
        description=clean_text(_clean(row.get("description"))),
        source=f"jobspy:{_clean(row.get('site')) or 'unknown'}",
        salary=f"{lo}-{hi} {cur}".strip() if lo or hi else "",
        contract=_clean(row.get("job_type")),
    )


def collect_jobspy(
    criteria: Criteria,
    *,
    scraper: Scraper | None = None,
    sleep: Sleeper = time.sleep,
) -> list[Posting]:
    if not criteria.jobspy_enabled:
        raise CollectorError("JobSpy is disabled: the user has not accepted the warning.")

    scraper = scraper or _default_scraper
    queries = [(role, place) for role in criteria.roles for place in (criteria.locations or [""])][:MAX_QUERIES]
    postings: list[Posting] = []
    for i, (role, place) in enumerate(queries):
        if i:
            sleep(PAUSE_SECONDS)
        try:
            rows = scraper(
                site_name=SITES,
                search_term=role,
                location=place or None,
                results_wanted=RESULTS_PER_QUERY,
                hours_old=criteria.max_age_days * 24,
                country_indeed="France",
            )
        except CollectorError:
            raise
        except Exception as exc:  # the library's own errors: stop at the first one
            if "429" in str(exc):
                raise RateLimited("Rate limited (HTTP 429).") from None
            raise CollectorError(f"JobSpy stopped on its first error ({type(exc).__name__}).") from None
        postings.extend(parse_row(r) for r in rows)
    return postings
