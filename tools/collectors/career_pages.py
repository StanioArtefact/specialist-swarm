"""
Career page collector, based on schema.org JobPosting structured data.

Many career sites embed a JSON-LD `JobPosting` block for search engines. We read
only that: it is deterministic and does not need a per-site scraper. Pages
without it return nothing; the Scout agent can still open such a page itself.
"""

from __future__ import annotations

import hashlib
import json
import re

import httpx

from tools.collectors.base import Posting, clean_text, make_client, parse_date, safe_request

_JSONLD = re.compile(
    r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>(.*?)</script>", re.IGNORECASE | re.DOTALL
)


def _walk(node):
    """Yield every dict in a JSON-LD structure (handles lists and @graph)."""
    if isinstance(node, list):
        for item in node:
            yield from _walk(item)
    elif isinstance(node, dict):
        yield node
        if "@graph" in node:
            yield from _walk(node["@graph"])


def _is_job(node: dict) -> bool:
    t = node.get("@type")
    return t == "JobPosting" or (isinstance(t, list) and "JobPosting" in t)


def _location(node: dict) -> str:
    loc = node.get("jobLocation")
    loc = loc[0] if isinstance(loc, list) and loc else loc
    if not isinstance(loc, dict):
        return ""
    addr = loc.get("address") or {}
    if isinstance(addr, str):
        return addr
    return ", ".join(x for x in (addr.get("addressLocality"), addr.get("addressRegion"), addr.get("addressCountry")) if isinstance(x, str))


def _salary(node: dict) -> str:
    base = node.get("baseSalary")
    if not isinstance(base, dict):
        return ""
    value = base.get("value") or {}
    if not isinstance(value, dict):
        return ""
    lo, hi, unit = value.get("minValue"), value.get("maxValue"), value.get("unitText", "")
    currency = base.get("currency", "")
    if lo is None and hi is None:
        single = value.get("value")
        return f"{single} {currency} {unit}".strip() if single is not None else ""
    return f"{lo}-{hi} {currency} {unit}".strip()


def parse_page(page_html: str, page_url: str) -> list[Posting]:
    postings = []
    for block in _JSONLD.findall(page_html):
        try:
            data = json.loads(block)
        except ValueError:
            continue
        for node in _walk(data):
            if not _is_job(node):
                continue
            org = node.get("hiringOrganization")
            company = org.get("name", "") if isinstance(org, dict) else (org if isinstance(org, str) else "")
            url = node.get("url") or page_url
            ident = node.get("identifier")
            ext = (ident.get("value") if isinstance(ident, dict) else ident) or url
            postings.append(
                Posting(
                    id="career:" + hashlib.sha1(str(ext).encode()).hexdigest()[:16],
                    title=clean_text(node.get("title", ""), 300),
                    company=clean_text(company, 200),
                    location=clean_text(_location(node), 200),
                    url=url,
                    date_posted=parse_date(node.get("datePosted")),
                    description=clean_text(node.get("description", "")),
                    source="career_page",
                    salary=_salary(node),
                )
            )
    return postings


def collect_career_pages(urls: list[str], client: httpx.Client | None = None) -> list[Posting]:
    client = client or make_client()
    postings: list[Posting] = []
    for url in urls:
        response = safe_request(client, "GET", url)
        postings.extend(parse_page(response.text, url))
    return postings
