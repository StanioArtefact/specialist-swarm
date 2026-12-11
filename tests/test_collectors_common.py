import json
from datetime import date

import httpx
import pytest

from tools.collectors.base import (
    CollectorError,
    Posting,
    RateLimited,
    clean_text,
    deduplicate,
    filter_by_age,
    make_client,
    parse_date,
    safe_request,
)
from tools.collectors.career_pages import collect_career_pages, parse_page
from tools.collectors.rss import collect_rss, parse_feed


def posting(**kw):
    base = dict(id="x:1", title="Data Scientist", company="Acme", location="Paris",
                url="https://a/1", date_posted=date(2026, 12, 1), description="d", source="x")
    return Posting(**{**base, **kw})


# ---------------------------------------------------------------- cleaning

def test_clean_text_strips_html_and_entities():
    assert clean_text("<p>Hello&nbsp;<b>world</b></p><ul><li>A</li><li>B</li></ul>") == "Hello world\nA\nB"


def test_clean_text_removes_script_tags_content_markup():
    assert "<" not in clean_text("<script>alert(1)</script>text")


def test_clean_text_caps_length():
    assert len(clean_text("x" * 10000)) == 6000


def test_clean_text_handles_none():
    assert clean_text(None) == ""


def test_parse_date_variants():
    assert parse_date("2026-12-01T10:00:00Z") == date(2026, 12, 1)
    assert parse_date("2026-12-01") == date(2026, 12, 1)
    assert parse_date("garbage") is None and parse_date(None) is None


# ------------------------------------------------------------ dedup / age

def test_deduplicate_by_url_and_by_key():
    a = posting(id="s:1")
    same_url = posting(id="s:2", title="Other", url="https://a/1")
    same_key = posting(id="s:3", url="https://b/9", title="data  scientist!", company="ACME")
    kept, dropped = deduplicate([a, same_url, same_key])
    assert [p.id for p in kept] == ["s:1"]
    assert {d["id"] for d in dropped} == {"s:2", "s:3"}


def test_deduplicate_keeps_different_locations():
    kept, _ = deduplicate([posting(id="1"), posting(id="2", url="https://a/2", location="Lyon")])
    assert len(kept) == 2


def test_filter_by_age_drops_old_keeps_undated():
    today = date(2026, 12, 11)
    old = posting(id="old", date_posted=date(2026, 10, 1))
    fresh = posting(id="fresh", date_posted=date(2026, 12, 5))
    undated = posting(id="nodate", date_posted=None)
    kept, dropped = filter_by_age([old, fresh, undated], 30, today)
    assert [p.id for p in kept] == ["fresh", "nodate"]
    assert dropped == [{"id": "old", "reason": "older than 30 days"}]


# ------------------------------------------------------------------- http

def client_for(handler):
    return make_client(transport=httpx.MockTransport(handler))


def test_safe_request_429_raises_rate_limited():
    c = client_for(lambda r: httpx.Response(429))
    with pytest.raises(RateLimited):
        safe_request(c, "GET", "https://x/?app_key=SECRET")


def test_safe_request_errors_never_leak_url_or_key():
    c = client_for(lambda r: httpx.Response(500))
    with pytest.raises(CollectorError) as exc:
        safe_request(c, "GET", "https://x/?app_key=SECRET")
    assert "SECRET" not in str(exc.value) and "https" not in str(exc.value)


def test_safe_request_network_error_is_sanitized():
    def boom(request):
        raise httpx.ConnectError("failed for https://x/?app_key=SECRET")

    with pytest.raises(CollectorError) as exc:
        safe_request(client_for(boom), "GET", "https://x/?app_key=SECRET")
    assert "SECRET" not in str(exc.value)


def test_user_agent_is_generic():
    seen = {}
    client_for(lambda r: seen.update(ua=r.headers["user-agent"]) or httpx.Response(200)).get("https://x")
    assert seen["ua"] == "job-search-swarm/0.1"


def test_posting_to_dict_serializes_date():
    assert posting().to_dict()["date_posted"] == "2026-12-01"


# -------------------------------------------------------------------- rss

RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Acme Jobs</title>
<item><title>Data Engineer</title><link>https://acme.com/j/1</link>
<description>&lt;p&gt;Build pipelines&lt;/p&gt;</description>
<pubDate>Mon, 07 Dec 2026 09:00:00 GMT</pubDate><guid>j1</guid></item></channel></rss>"""


def test_parse_feed():
    [p] = parse_feed(RSS)
    assert p.title == "Data Engineer" and p.company == "Acme Jobs" and p.source == "rss"
    assert p.date_posted == date(2026, 12, 7) and p.description == "Build pipelines" and p.location == ""
    assert p.id.startswith("rss:")


def test_collect_rss_via_client():
    c = client_for(lambda r: httpx.Response(200, content=RSS))
    assert len(collect_rss(["https://acme.com/feed"], client=c)) == 1


# ----------------------------------------------------------- career pages

JOB = {
    "@context": "https://schema.org", "@type": "JobPosting", "title": "ML Engineer",
    "description": "<p>Ship models</p>", "datePosted": "2026-12-03",
    "hiringOrganization": {"@type": "Organization", "name": "Beta SAS"},
    "jobLocation": {"@type": "Place", "address": {"addressLocality": "Lyon", "addressCountry": "FR"}},
    "baseSalary": {"currency": "EUR", "value": {"minValue": 55000, "maxValue": 65000, "unitText": "YEAR"}},
    "identifier": {"value": "ML-42"}, "url": "https://beta.fr/jobs/ml-42",
}


def page(*blocks):
    return "<html>" + "".join(f'<script type="application/ld+json">{json.dumps(b)}</script>' for b in blocks) + "</html>"


def test_parse_page_extracts_jobposting():
    [p] = parse_page(page(JOB), "https://beta.fr/careers")
    assert (p.title, p.company, p.location) == ("ML Engineer", "Beta SAS", "Lyon, FR")
    assert p.salary == "55000-65000 EUR YEAR" and p.date_posted == date(2026, 12, 3)
    assert p.description == "Ship models" and p.url == "https://beta.fr/jobs/ml-42"


def test_parse_page_handles_graph_and_lists():
    assert len(parse_page(page({"@graph": [{"@type": "WebSite"}, JOB]}, [JOB]), "u")) == 2


def test_parse_page_ignores_invalid_json_and_other_types():
    html = '<script type="application/ld+json">{broken</script>' + page({"@type": "Organization"})
    assert parse_page(html, "u") == []


def test_parse_page_does_not_invent_salary():
    job = {k: v for k, v in JOB.items() if k != "baseSalary"}
    assert parse_page(page(job), "u")[0].salary == ""


def test_collect_career_pages_via_client():
    c = client_for(lambda r: httpx.Response(200, text=page(JOB)))
    assert len(collect_career_pages(["https://beta.fr/careers"], client=c)) == 1
