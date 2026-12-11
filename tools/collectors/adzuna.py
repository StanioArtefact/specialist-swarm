"""
Adzuna collector (France endpoint).

Verified against Adzuna's public docs: endpoint pattern, `app_id`/`app_key`
query params, `what`, `where`, `results_per_page`, `salary_min`, `permanent`,
`full_time`, `content-type=application/json`, and the result fields. The
`description` field is only a snippet; `redirect_url` leads to the full ad.

Not officially documented (third-party only): `max_days_old` and `sort_by=date`.
We send them because an ignored parameter is harmless, and we ALSO filter by
age client-side, so correctness does not depend on them. `contract_type`,
`contract_time`, `salary_*` and `count` are optional in responses.

Credentials come from ADZUNA_APP_ID / ADZUNA_APP_KEY (never logged).
"""

from __future__ import annotations

import os
import time

import httpx

from tools.collectors.base import (
    CollectorError,
    Posting,
    Sleeper,
    clean_text,
    make_client,
    parse_date,
    safe_request,
)
from tools.config import Criteria

BASE_URL = "https://api.adzuna.com/v1/api/jobs"
COUNTRY = "fr"
PAGE_SIZE = 50
PAUSE_SECONDS = 1.0


def _salary(result: dict) -> str:
    lo, hi = result.get("salary_min"), result.get("salary_max")
    if lo is None and hi is None:
        return ""
    predicted = str(result.get("salary_is_predicted", "0")) in {"1", "True", "true"}
    label = f"{lo}-{hi} EUR/year" if lo != hi else f"{lo} EUR/year"
    return label + (" (estimated by Adzuna)" if predicted else "")


def parse_result(result: dict) -> Posting:
    location = result.get("location") or {}
    company = result.get("company") or {}
    return Posting(
        id=f"adzuna:{result.get('id', '')}",
        title=clean_text(result.get("title", ""), 300),
        company=clean_text(company.get("display_name", ""), 200),
        location=clean_text(location.get("display_name", ""), 200),
        url=result.get("redirect_url", ""),
        date_posted=parse_date(result.get("created")),
        description=clean_text(result.get("description", "")),
        source="adzuna",
        salary=_salary(result),
        contract=" ".join(x for x in (result.get("contract_type"), result.get("contract_time")) if x),
    )


def collect_adzuna(
    criteria: Criteria,
    *,
    client: httpx.Client | None = None,
    app_id: str | None = None,
    app_key: str | None = None,
    pages: int = 1,
    sleep: Sleeper = time.sleep,
) -> list[Posting]:
    app_id = app_id or os.environ.get("ADZUNA_APP_ID")
    app_key = app_key or os.environ.get("ADZUNA_APP_KEY")
    if not app_id or not app_key:
        raise CollectorError("Adzuna credentials missing (ADZUNA_APP_ID / ADZUNA_APP_KEY).")

    client = client or make_client()
    postings: list[Posting] = []
    places = criteria.locations or [""]

    first = True
    for role in criteria.roles:
        for place in places:
            for page in range(1, pages + 1):
                if not first:
                    sleep(PAUSE_SECONDS)
                first = False
                params = {
                    "app_id": app_id,
                    "app_key": app_key,
                    "what": role,
                    "results_per_page": PAGE_SIZE,
                    "max_days_old": criteria.max_age_days,
                    "sort_by": "date",
                    "content-type": "application/json",
                }
                if place:
                    params["where"] = place
                if criteria.min_salary_eur:
                    params["salary_min"] = criteria.min_salary_eur
                if criteria.contract_types == ["CDI"]:
                    params["permanent"] = 1
                response = safe_request(client, "GET", f"{BASE_URL}/{COUNTRY}/search/{page}", params=params)
                try:
                    results = response.json().get("results", [])
                except ValueError:
                    raise CollectorError("Adzuna returned invalid JSON.") from None
                postings.extend(parse_result(r) for r in results)
                if len(results) < PAGE_SIZE:
                    break
    return postings
